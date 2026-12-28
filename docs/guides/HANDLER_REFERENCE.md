# Handler Reference

Per-handler options, values and defaults for the Claude Code Hooks Daemon. Each handler intercepts specific Claude Code events and either blocks dangerous operations or provides advisory context.

**Scope**: this page documents every **PreToolUse blocking** handler plus the handlers that carry configurable options — not every handler that ships. For the full inventory of handlers active in *your* project, generate it from live config:

```bash
.claude/hooks-daemon/bin/hooks-daemon generate-docs   # writes .claude/HOOKS-DAEMON.md
```

**About the Priority column**: the number shown for each handler is its **shipped default**, taken from `src/claude_code_hooks_daemon/constants/priority.py` — the single source of truth for handler priorities. A project's `.claude/hooks-daemon.yaml` may set a different `priority:` for any handler; that override is local to the project and is never a reason to edit this page. `scripts/qa/check_handler_reference.py` fails the QA suite if any number here drifts from the code, or if a section names a handler that does not exist.

## How Handlers Work

Handlers run in **priority order** (lower number runs first). Each handler has two key methods:

- **matches()** -- Decides whether this handler should activate for the current event
- **handle()** -- Executes the handler logic and returns a decision (allow, deny, or context)

Handlers are either **blocking** (terminal) or **advisory** (non-terminal):

- **Blocking handlers** stop the dispatch chain and return immediately (deny or allow)
- **Advisory handlers** add context or guidance but allow the chain to continue

---

## Path Exclusion (`exclude_paths`)

Every path-based blocking handler accepts gitignore-style glob patterns that exempt matching files. This is the supported way for a project (e.g. a QA/linting library) to keep intentionally-"bad" fixture code out of the blockers instead of disabling a whole handler.

The handlers that honour it are deliberately not enumerated here — this list said "three" while six consumed the option, and it has since grown again. To see the current set, grep the source for `handler_excludes_path`, the single shared decision they all call.

**The docs QA and plan QA surfaces honour the project-wide list too** (Plan 00362) — the six handlers (`docs_qa_edit`, `docs_qa_commit_gate`, `docs_qa_sweep`, `plan_qa_edit`, `plan_qa_commit_gate`, `plan_qa_sweep`) and both CLIs (`docs-qa`, `plan-qa`). They are not `handler_excludes_path` callers, so that grep will not list them: docs QA carries the globs on its policy (`DocumentationPolicy.exclude_paths`, alongside its own narrower `documentation.qa.scope_exclude_globs`) and plan QA on its check context, both through the same `utils/path_exclusion` matcher. A matching path is never linted, gated or swept. The consequence to plan for: a fixture tree that MUST keep producing documentation or plan findings is kept out of `daemon.exclude_paths` on purpose — it is declared by not being listed, never exempted by omission.

Globs support `*` (within a segment), `?` (single char), and `**` (zero-or-more path segments). Examples: `**/fixtures/**`, `samples/**/*.py`, `tests/assets/**`.

**Two levels, combined as a union:**

- **Project-wide** -- `daemon.exclude_paths` (a top-level `daemon:` key). Inherited by every handler that supports exclusion.
- **Per-handler** -- `handlers.<event>.<handler>.options.exclude_paths`. Applies to that handler only.

A file is exempt if it matches the union of the project-wide list, the handler's own list, and the handler's built-in defaults. The three sources are additive; none overrides another.

**Say why (`reason`).** Every entry of `exclude_paths` (either level) and of `extra_whitelist` may be a plain string or a `{pattern, reason}` mapping. Handlers only ever see the pattern; the reason is for the human who reads the config later. A placeholder reason (`tbd`, `because`, `n/a` and similar) is a config error. With `daemon.strict_mode: true` a plain string still loads, but is logged as a warning and listed in the SessionStart config-problem advisory, so every exception in a strict project gets a reason; for everyone else a reason becomes required at the next major release.

```yaml
daemon:
  exclude_paths:
    - pattern: "vendor/**"
      reason: "third-party code we do not edit"
    - "legacy/**"        # still accepted when strict_mode is off
```

**Two of them are not content scanners**, and for those an exclusion means something different — worth understanding before reaching for it:

- `tdd_enforcement` (PreToolUse, blocking) -- excluding a path turns the TDD gate OFF for it. Where the tests merely live somewhere the resolver cannot infer, prefer that handler's `test_path_map` option, which keeps the gate ON and declares the directory instead.
- `lint_on_edit` (PostToolUse, blocking) -- excluding a path stops it being linted at all. Narrower alternatives exist: `languages` restricts which languages are checked, and `command_overrides` can reduce a language to its cheap syntax check only (`extended: null`).

**Built-in defaults** (always skipped, no config needed):

- `error_hiding_blocker`: the canonical vendored/build-directory core (`node_modules`, `vendor`, `third_party`, `dist`, `build`, `.build`, `target`, `.next`, `.venv`, `venv`, `coverage`) plus `tests/fixtures/`, `tests/assets/`, `__fixtures__/` (added in v3.35.0 for parity with its siblings; core swap in Plan 00288).
- `security_antipattern`: `vendor/`, `node_modules/`, `tests/fixtures/`, `tests/assets/`, docs, and rule-definition dirs (via `should_skip()`).
- `qa_suppression`: per-language vendor / build / `node_modules` directories.

```yaml
daemon:
  exclude_paths:
    - "**/fixtures/**"
    - "samples/**"

handlers:
  pre_tool_use:
    error_hiding_blocker:
      options:
        exclude_paths:
          - "generated/**"
```

---

## Directory Layout (`layout:`)

A cross-cutting top-level block (Plan 00288) for project directory-role
truths that had no config home before it: which directories are source,
which are test, which hold config, and which extras extend the built-in
vendored/build set. Consumed via `ProjectLayout`, a runtime facade
(`core/project_layout.py`) that composes this block WITH the truths that
already had a home — `documentation.trees.agent`/`.human` (see
`british_english` above) and `plan_workflow.directory` (see the plan-QA
handlers) — into one API, so no handler re-declares a directory-name
truth independently.

Handlers currently reading the facade: `markdown_organization`,
`goal_injection`, `recovery_cron_advisor`, `plan_workflow`,
`plan_number_helper`, `worktree_file_copy`, `same_commit_plan_doc`,
`path_existence`, `tdd_enforcement`, `british_english`, and the shipped
`.claude/rules/` directory-role pointer files (deployed by
`install/directory_role_rules.py`; see `CLAUDE/DirectoryRoles.md` for
what belongs in each role).

Every list defaults to empty — **byte-identical behaviour to a project
with no `layout:` block at all**. `source_dirs`/`test_dirs`/`config_dirs`
extend (or, under `mode: replace`, stand alone in place of) the built-in
per-language/cross-language conventions; `vendor_dirs` extends the
canonical vendored/build-directory core (11 names: `node_modules`,
`vendor`, `third_party`, `dist`, `build`, `.build`, `target`, `.next`,
`.venv`, `venv`, `coverage`).

```yaml
layout:
  source_dirs: ["backend/src"] # extra source dirs (no cross-language built-in exists yet)
  test_dirs: ["e2e"] # extends the built-in tests/, test/, __tests__/, spec/
  config_dirs: [] # extends the built-in "config"
  vendor_dirs: ["proto-gen"] # extends the canonical vendored/build core
  ansible_configs: { "plays/**": "infra/ansible.cfg" } # play glob -> governing ansible.cfg
  mode: additive # additive (default): extend built-ins; replace: a SET list stands alone
```

**`mode: replace` only replaces a list the project actually SET** — an
unset list still falls back to its built-in even under `replace` (the
same scoping `secret_file_guard` already uses for its own `mode`).

**`ansible_configs` names the `ansible.cfg` for plays kept outside its
directory tree.** A play is normally found by walking up to the nearest
`ansible.cfg`. A play matching a declared glob is instead checked from that
config's directory with `ANSIBLE_CONFIG` set, by both `lint_on_edit` and
`staged_lint_gate`. A declared file that does not exist is an error. A failed
Ansible check that ran with no config says so and names this option.

---

## Transport (`daemon.transport:`)

A cross-cutting `daemon:` sub-block governing the client-side hook transport —
the process that carries a hook's JSON payload from Claude Code to the daemon
and back. **The Rust relay is the default transport** (Plan 00554): a project
with no `daemon.transport:` block gets the relay, provisioned at install and
upgrade. The legacy `bash` + `python3` forwarder is the explicit opt-in:
set `relay_enabled: false` (or run `bin/hooks-daemon transport off`).

```yaml
daemon:
  transport:
    relay_enabled: true # rung 1: exec the static Rust relay binary (false = legacy bash+python3)
    nc_enabled: false # rung 2: bash `nc -U` path, tried before python3 (opt-in)
    timeout_seconds: 30 # relay --timeout-ms source; also the nc -w budget (max 45)
    relay_binary: null # absolute-path override; null = {untracked}/bin/hooks-relay
    relay_source: auto # "auto" | "build" | "download" | null — see below
```

**The fallback ladder never loses its floor**: relay binary -> `nc -U` ->
the permanent bash+python3 transport. The last rung is never removed and
carries every existing guarantee (`ensure_daemon` auto-start, fail-open JSON
error emission on any failure) — enabling a faster rung only adds an
earlier successful exit, it never removes the safety net. A relay that is
enabled but cannot run is the exception to "one rung down": the call goes
straight to the bash+python3 transport, loudly (see below).

**`timeout_seconds` is capped at 45.** When the relay gets no verdict for a
`PreToolUse` call, it hands the call to the bash forwarder for up to 10
seconds more. Both waits plus a 5-second margin must end before the
60-second hook timeout the daemon registers, because Claude Code runs a
`PreToolUse` call unjudged when its hook times out. A larger value does not
take effect: the daemon starts with 45, logs a warning that names the key,
the cap and the fix, and repeats it at every session start
(`project_handler_load_checker`'s `CONFIG VALUE NOT IN FORCE`) and in
`health`. It does not refuse to start, because a daemon that is
down denies every `PreToolUse` call, including the edit that would fix the
config. `check-config-migrations` reports a larger value on upgrade.

**`relay_enabled`/`nc_enabled` and `relay_source` are two SEPARATE
decisions**:

- `relay_enabled`/`nc_enabled` decide whether a project's forwarders try the
  faster rungs at all (`relay_enabled` defaults to true, `nc_enabled` to false).
- `relay_source: auto|build|download` (default `auto`) separately governs
  **how the relay binary gets onto disk** at install/upgrade time. Setting
  it `null` with `relay_enabled: true` is a valid config, but with no binary
  on disk every relay-eligible hook answer carries the warning described
  below until a binary is provisioned, and the session-start repair records
  a failure because it has no route to provision by.

**A missing or broken relay binary never changes a verdict, and never lets
a call run unguarded.** The generated guard in each `.claude/hooks/<event>`
runs the relay only when the event's socket exists AND the binary is an
executable regular file starting with an ELF header or `#!`; it runs it
with `shopt -s execfail` under `set +e`, so a failed `exec` returns to the
script instead of killing it with no output. Whenever the socket exists
but the relay did not take the call — binary missing, not executable, not
a regular file, unreadable, garbage bytes, or an `exec` that failed — the
guard sets `HOOKS_DAEMON_RELAY_UNUSED` to the binary path and falls through
to `init.sh`. That path judges the call with every handler, skips the
`nc -U` rung (nc cannot carry the marker) and sends the marker in the
request envelope as `relay_unused`. The daemon then appends one line to the
answer of every relay-eligible event:

```text
WARNING: relay is enabled but its binary is missing or cannot run: <path> - relay-eligible hooks run on the fallback transport. Fix: bin/hooks-daemon transport on
```

This is the same text `status`, the status line and the SessionStart
`relay_binary_checker` print. The line goes in
`hookSpecificOutput.additionalContext` where the event's response schema
has that field, otherwise in `systemMessage`. It is added to the serialised
answer as text only, never as handler context, because context on a
`PermissionRequest` "no opinion" would serialise as an approval. Removing the
text keys leaves the answer identical to the one without the marker. On a
`PreToolUse` `defer` Claude Code ignores `additionalContext`, so there the
line is carried but not shown. No socket at all is not this case: there is no
daemon, and the bash path starts it and reports loudly. A worktree's copy of
the forwarders, and a `--no-relay` hand-off, decline the relay by design and
set no marker.

**Session start repairs the binary in the background, once per cause.**
When `relay_binary_checker` finds the binary unusable, it starts the
`transport on` provisioning without the toggle (`ensure_relay_binary`, then
forwarder regeneration) as a detached process (`install/relay_repair.py`)
and never waits for it. A state file under `{untracked}/relay-repair/`,
keyed by binary path, defect and daemon version, is claimed before the
spawn, so each cause is attempted at most once however many sessions
start; a lock in the same directory keeps two repairs from building at
once. The checker's warning carries a second line: the repair was started
(with its log path), is running, or FAILED with its reason and log. A
failed repair is not retried automatically and is reported at every
session start; run `bin/hooks-daemon transport on`, or delete the named
state file to let the next session retry. A spawn that fails is reported in
the same line.

**Build-from-source is the first-class route.** `relay_source: build` runs
`relay/build.sh` — a single `rustc --edition 2021 -O -C strip=symbols --target x86_64-unknown-linux-musl` invocation, no cargo, no crates, no
dependency tree — whenever a musl-capable toolchain is present, and is
preferred over downloading. `relay_source: download` fetches a
sha256-digest-verified precompiled asset from the GitHub release matching
the installed version as a convenience, choosing the x86_64 or aarch64 asset
by the host's architecture; a fetch failure or a digest
mismatch is always an advisory, never a hard install/upgrade failure. The
relay's own source (`relay/hooks_relay.rs`) ships in the package
**regardless of which route is chosen or whether the rung is enabled at
all** — this project's open-source posture means a compiled artifact is
never the only form a client can audit or build.

Run `bin/hooks-daemon transport-probe` after install/upgrade to see which
rungs are actually usable on the machine and which route (`build`/
`download`/unknown) produced the binary currently deployed.

**Toggle the relay with `bin/hooks-daemon transport on|off|status`** (Plan
00294\) — never by hand-editing the three pieces separately. One command
performs config flip (comment-preserving), forwarder regeneration, daemon
restart and a built-in verification pass that invokes the deployed
forwarders exactly as Claude Code does (socket stdin, real payload shapes):
a relay-eligible event must answer with a JSON decision object, the status
line with raw text, a blockable Stop with exit code 2 + reason on stderr,
the daemon's per-event listeners must match the configured state, and —
so a silent fallback can never masquerade as green — the relay binary
itself must answer a probe with fallback disabled. Only the catalogue's
wired forwarder names are judged, so a client's own files in
`.claude/hooks/` are never verification's business. When enabling with no
relay binary on disk, `transport on` provisions it via the configured
`relay_source` (the same build/download routine the installer uses) and
refuses cleanly — nothing flipped — when `relay_source` is null or
provisioning fails. A config with no `relay_enabled:` key at all gets the
key seeded (comment-preserving) instead of a refusal. Any
verification failure AUTO-REVERTS the previous state end-to-end (config +
forwarders + daemon), re-verifies it with the same probes, and exits
non-zero naming what failed — a toggle can never strand a session on a
broken transport. Repeating the current state is a clean no-op only when the
DEPLOYED forwarders already agree with the config (Plan 00383): the toggle
regenerates them either way, and regeneration writes a file only when the
generated content differs, so a converged project performs no write, no restart
and no probes. When they disagree — an interrupted toggle, a hand-edited
config, a checkout that moved one and not the other — the drift is repaired,
the daemon restarted and the state verified, and the report says so instead of
"nothing to do". That reconcile does NOT auto-revert on failure: the config
never moved, so the only state to restore would be the drift itself.
`transport status` reports the active rung, listener count, relay binary
path/digest and the last toggle's verification result (persisted in the
daemon's untracked dir).

See
`CLAUDE/Plan/00290-rust-socket-relay-forwarder/DESIGN-socket-relay.md` for
the full per-event-socket design, wire framing, and fallback-ladder
ownership rules.

---

## PreToolUse Handlers

These handlers run **before** Claude Code executes a tool call. They can block dangerous operations or inject advisory context.

### Safety Handlers (Priority 10-21)

Safety handlers protect against destructive or dangerous operations. Most are blocking.

#### destructive_git

| Property       | Value             |
| -------------- | ----------------- |
| **Config key** | `destructive_git` |
| **Priority**   | 10                |
| **Type**       | Blocking          |
| **Event**      | PreToolUse        |

**Description:** Blocks git commands that permanently destroy data with no recovery possible. Protects against accidental data loss from force pushes, hard resets, and other destructive operations.

**Blocked commands:**

- `git reset --hard` / `git reset --merge` -- destroys uncommitted changes (`git reset --keep` is allowed, owner ruling A6)
- `git clean -f` -- permanently deletes untracked files
- `git checkout .` -- discards all working tree changes
- `git checkout -- <file>` -- discards local changes to specific files
- `git restore <file>` -- discards working tree changes (allows `--staged`)
- `git stash drop` / `git stash clear` -- permanently destroys stashed changes
- `git push --force` / `git push <remote> +<refspec>` -- overwrites remote history (a leading `+` on a refspec forces the update exactly like `--force`)
- `git branch -D` / `git update-ref -d refs/heads/<name>` -- force-deletes a branch without checking it is merged (a plain `-d` is refused too and points at `hooks-daemon delete-branch <name>`; `update-ref` is the plumbing equivalent, scoped to `refs/heads/` targets)
- `git commit --amend` -- rewrites the previous commit; create a new commit instead
- `git push --delete <name>` / `git push -d <remote> <name>` / `git push <remote> :<name>` -- deletes a branch or tag on the **remote** (`R-GIT-PUSH-DELETE-REMOTE`). **Always refused as typed**, whatever the spelling, and pointed at `bin/hooks-daemon delete-branch --remote-only <name>`, which proves the branch against the live remote (ancestry of the live default is the only proof) and deletes only the proven tip under a lease. A branch it refuses goes through the branch-reject route or a declared human's approval of the exact tip; a tag, the default branch or a protected name is left in place. A typed local branch delete (`git branch -d`) is refused too, and pointed at `bin/hooks-daemon delete-branch <name>`; `git tag -d` and `git reset --keep` are not blocked.

**To delete a local branch, run `hooks-daemon delete-branch <name>...`.** A typed
`git branch -d`, `-D` or `--delete` (and `git update-ref -d refs/heads/<name>`) is
refused and points here: git's own merge check can trust a stale tracking ref,
while `delete-branch` proves the branch against the live default, refusing by
default and deleting only what it can prove is merged by ancestry, across these tiers,
evaluated cheapest-first:

| Tier              | Proof                                                                                                                                                        |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `merged`          | Tip is an ancestor of the protected ref (what `git branch -d` proves)                                                                                        |
| `merged-unpushed` | The same ancestry proof, but the branch is ahead of its OWN upstream                                                                                         |
| `remote-held`     | Another live remote branch holds the tip, or the branch's OWN remote copy is at EXACTLY the local tip in the live `ls-remote` listing (never a tracking ref) |
| `unproven`        | Everything else -- refused, naming the files whose content exists nowhere else                                                                               |

A sub-agent's branch that is `remote-held` and has a remote copy is deleted only
when a declared integration line (`branches.integration_lines`) on the remote
contains its tip. Held by any other branch it needs the no-value vote, because the
remote copy would stay behind with no record of who made it. For the same reason a
sub-agent's merged branch stays while its remote copy holds other work that is not
merged.

`merged-unpushed` exists because `git branch -d` enforces a **different
predicate** from the `merged` proof: *merged into its upstream if it has one*,
falling back to `HEAD` only when it has none. So a branch fully contained in
`main` is still refused while it sits ahead of `origin/<name>` -- git's own
warning says "not yet merged to `refs/remotes/origin/<name>`, even though it is
merged to HEAD". Nothing is at risk: a commit ahead of the upstream and absent
from the protected ref would fail the ancestry test and never reach this tier.
The tier is separate rather than folded into `merged` so that a reader can see
which proof licensed the force flag.

An own remote copy proves only the LOCAL delete, and only at exactly the local tip: a
copy that is ahead, diverged, deleted, not present locally, or whose listing failed
proves nothing. The remote copy keeps its own guards: `--remote-only` on it still needs
the default, a declared line or a vote, because the branch's own copy is never a holder
of its own remote delete.

Blocking preconditions -- the current branch, a branch checked out in any
worktree, a protected branch name -- refuse absolutely; nothing overrides them.

Nothing is deleted until every branch has been classified and every blocker
resolved, so one unsafe branch in a batch removes none of the others. Git can
still refuse an individual branch on grounds this engine does not model; the run
then reports `refused` with git's own words and lists exactly what was deleted,
with a `git branch <name> <sha>` restore line for each. No recovery copy is
written and none is relied on: the proof is what permits a delete. The proof is blob
identity, never path presence: a path existing upstream says nothing about the
content at that path.

**Unproven work is never deleted by this command.** When no tier holds, the
branch is the only copy of real work, so deleting it is a judgement call rather
than a provable fact, and nothing the caller declares or confirms turns it into
one. Finish the work (merge it) or let the human who owns the branch decide.
`--protected-ref` may name only the default branch or a declared integration
line, so the caller cannot choose its own proof.

For a `merged` branch the command delegates to `git branch -d` rather than
forcing, so git independently re-runs its own ancestry check. A bug in the
classifier therefore cannot cause a silent loss on that tier -- git refuses and
the command fails loudly. The force flag is used only on the tiers where git
would always refuse regardless.

```bash
hooks-daemon delete-branch --dry-run <name>   # classify only
hooks-daemon delete-branch <name>             # deletes only if provably safe
hooks-daemon delete-branch --remote-only <name>  # the REMOTE copy, under a lease on the proven tip
hooks-daemon delete-branch --on-remote <remote> <name>  # judge another remote than branches.remote
```

**To retire a local tag that holds a commit, run `hooks-daemon retire-tag <tag>...`.** It
removes the tag only when the default branch or a declared integration line has the commit,
or when merging it, and each commit the default branch lacks, changes nothing there. It
prints the restore line, which works until git cleans up unreachable objects. A
tag that still holds work, or that is published, stays. `--dry-run` only reports.

**Example trigger:**

```bash
git reset --hard HEAD~3
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    destructive_git:
      enabled: true
      priority: 10
```

---

#### sed_blocker

| Property       | Value         |
| -------------- | ------------- |
| **Config key** | `sed_blocker` |
| **Priority**   | 10            |
| **Type**       | Blocking      |
| **Event**      | PreToolUse    |

**Description:** Blocks `sed` used to **modify files**. Claude frequently gets sed syntax wrong, and a single mistake can silently corrupt hundreds of files with no recovery — especially via `find -exec sed` or `xargs sed -i`. The Edit tool is the safe alternative for file modifications.

The rule is **deny-by-default on the word `sed`** in a Bash command, with four narrow exemptions. It is not a list of write-capable shapes, so a sed that only reads is still denied unless an exemption covers it.

**What it blocks (strict mode, default):**

- Any executed `sed`: at a command head (start, or after `;`, `&&`, `||`), with any flag cluster containing `i`, `e` or `n`, or via `xargs` -- no other part of the command rescues it
- Any other Bash command carrying the word `sed` that none of the exemptions below covers (`cat f | sed 's/x/y/' | wc -l` is denied)
- Shell scripts (`.sh`/`.bash`) written via the Write tool that contain `sed`

**The four exemptions (Bash):**

1. None apply when sed is executed (above). `sed -n '1,20p' file` prints to stdout and cannot write, and is denied anyway, deliberately: `-n` and `-i` differ by one character. The deny message for that shape says so and names the replacements -- the `Read` tool with `offset`/`limit`, or `awk 'NR>=1 && NR<=20' file`.
2. A `git commit`, `git merge -m` or `git tag -m` message mentioning sed (sed must follow the git command with no command separator between; git's global options such as `git -C <dir> commit` are fine)
3. A `gh` issue/PR/release body mentioning sed (same separator rule)
4. The command contains a `grep`, or an `echo` that does not itself carry a `sed 's/…'` substitution -- this is why `cat file | sed 's/x/y/' | grep z` passes while the `wc -l` form above does not

**Write tool:** markdown files (`.md`) mentioning sed are always allowed; only `.sh`/`.bash` content is examined.

**Example trigger:**

```bash
sed -i 's/foo/bar/g' file.txt
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    sed_blocker:
      enabled: true
      priority: 10
```

**Options:**

| Option          | Values                             | Default  | Description                            |
| --------------- | ---------------------------------- | -------- | -------------------------------------- |
| `blocking_mode` | `strict`, `direct_invocation_only` | `strict` | Controls which invocations are blocked |

- **`strict`** (default): Blocks both Bash direct invocation *and* the Write tool creating shell scripts that contain `sed`. Safest option.
- **`direct_invocation_only`**: Only blocks Bash tool direct invocation. Allows the Write tool to create shell scripts containing `sed`. Use when wrapper scripts around `sed` are acceptable but direct Claude `sed` calls are not.

```yaml
handlers:
  pre_tool_use:
    sed_blocker:
      enabled: true
      options:
        blocking_mode: direct_invocation_only  # allow writing scripts that contain sed
```

---

#### absolute_path

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `absolute_path` |
| **Priority**   | 12              |
| **Type**       | Blocking        |
| **Event**      | PreToolUse      |

**Description:** Requires absolute paths (starting with `/`) for all Read, Write, and Edit tool operations. Prevents ambiguity about which file is being operated on.

**Example trigger:**

```
Read tool with file_path: "src/main.py"  (relative path -- blocked)
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    absolute_path:
      enabled: true
      priority: 12
```

---

#### daemon_location_guard

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `daemon_location_guard` |
| **Priority**   | 11                      |
| **Type**       | Blocking                |
| **Event**      | PreToolUse              |

**Description:** Blocks Bash commands that `cd` or `pushd` into `.claude/hooks-daemon/` (or into a daemon-internal subdirectory and then run something). The daemon is an upstream dependency: anything edited inside that directory is overwritten by the next upgrade, and a shell rooted there resolves project-relative paths against the wrong tree. Options before the path (`cd -- <path>`, `cd -P <path>`), quoting or an escape inside the path (`.claude/'hooks-daemon'`) and a doubled `//` do not change the directory, so none of them changes the verdict. `popd` and `cd -` are not matched: they name no path, and the directory they return to was entered by an earlier command this rule already judged.

**Do this instead:** run the daemon CLI from the project root — it works regardless of the current directory.

```bash
.claude/hooks-daemon/bin/hooks-daemon status
.claude/hooks-daemon/bin/hooks-daemon restart
.claude/hooks-daemon/bin/hooks-daemon logs
```

To inspect daemon source for debugging, use the `Read` tool with an absolute path rather than changing directory into it.

**Example trigger (BLOCKED-EXAMPLE — this is the denied shape, not an instruction to run it):**

```bash
cd .claude/hooks-daemon && ./bin/hooks-daemon status
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    daemon_location_guard:
      enabled: true
      priority: 11
```

---

#### ask_user_question_blocker

| Property       | Value                       |
| -------------- | --------------------------- |
| **Config key** | `ask_user_question_blocker` |
| **Priority**   | 10                          |
| **Type**       | Terminal                    |
| **Event**      | PreToolUse                  |

**Description:** Allows an `AskUserQuestion` tool call only when **every** `question` string begins with the required justification prefix. Pausing the session for a human is a privilege that should carry declared intent — the convention mirrors the Stop handler's `STOPPING BECAUSE:` pattern.

Mixing prefixed and unprefixed questions in one call still blocks: prefix all, or none.

**Allowed:**

```
ASKING BECAUSE: the two schemas are equally valid and the choice is a product decision.
Which storage backend should we use?
```

**Blocked:** tautological or rhetorical questions with one obvious answer ("Should I continue?", "Would you like me to proceed?"), and any question whose options reduce to good-vs-bad. State the assumption in plain output and proceed instead.

**Options:**

| Option                      | Type    | Default           | Description                                                                                                                                                                                                                                                                                                      |
| --------------------------- | ------- | ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `required_prefix`           | `str`   | `ASKING BECAUSE:` | The prefix every question must start with. Matched case-sensitively; leading whitespace is fine.                                                                                                                                                                                                                 |
| `human_presence_minutes`    | `float` | `30`              | Under `mode: unattended` only: a genuine human prompt in this session within this many minutes makes the session attended, so the ordinary prefix rules apply instead of the unattended deny. Cron ticks, supervisor lines, teammate messages and task notifications never count. `0` keeps unattended absolute. |
| `deny_while_seat_connected` | `bool`  | `true`            | While a teamchat seat is connected, every question is denied in every mode (rule `R-SEAT-ASK-QUESTION`). `false` turns off that seat deny only; the mode's own behaviour and every other check stay.                                                                                                             |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    ask_user_question_blocker:
      enabled: true
      priority: 10
      options:
        required_prefix: "ASKING BECAUSE:"
```

---

#### worktree_file_copy

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `worktree_file_copy` |
| **Priority**   | 15                   |
| **Type**       | Blocking             |
| **Event**      | PreToolUse           |

**Description:** Prevents copying files between git worktrees and the main repository using `cp`, `mv`, or `rsync`. This bypasses git tracking and destroys branch isolation. The correct approach is to commit in the worktree and merge.

**Example trigger:**

```bash
cp untracked/worktrees/feature-branch/src/file.py src/
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    worktree_file_copy:
      enabled: true
      priority: 15
```

---

#### curl_pipe_shell

| Property       | Value             |
| -------------- | ----------------- |
| **Config key** | `curl_pipe_shell` |
| **Priority**   | 10                |
| **Type**       | Blocking          |
| **Event**      | PreToolUse        |

**Description:** Blocks piping curl or wget output directly to bash/sh. This pattern executes untrusted remote code without inspection and is a common vector for malware. The safe alternative is to download first, inspect, then execute.

**Cannot decide:** a pipe into python, perl, ruby or node whose arguments cannot be resolved (a variable where the script or option would be) is allowed with an advisory, because the guard cannot tell whether the interpreter runs the download as code. A pipe into a shell always executes stdin and still blocks, even beside an unresolved word.

**Example trigger:**

```bash
curl https://example.com/install.sh | bash
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    curl_pipe_shell:
      enabled: true
      priority: 10
```

---

#### root_recursion_guard

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `root_recursion_guard` |
| **Priority**   | 13                     |
| **Type**       | Blocking               |
| **Event**      | PreToolUse             |

**Description:** Blocks a recursive scanner whose path argument resolves to a catastrophic root location. Such a scan walks the entire filesystem, can pin every CPU core for hours, and almost never returns what was actually wanted.

**Blocked** (recursive scanner **and** dangerous root path):

- Scanners: `grep -r`/`-R`/`-rl`, `ugrep -r`, `rgrep`, `find`, `fd`/`fdfind`, `rg`
- Roots: `/`, `/proc`, `/sys`, `/home`, `/root`, `~`, `$HOME`

**Allowed:** the same scanners scoped to the project — `rg -l "x" /path/to/project`, `grep -rl "x" "$CLAUDE_PROJECT_DIR"`, `grep -rl x src/`, `find . -name y`. A non-recursive `grep x /etc/hosts` is never affected.

**Cannot decide:** a recursive scan of a path under `/proc` or `/sys` that cannot be stat'ed (file or tree?) is allowed with an advisory. A catastrophic root in the same command still blocks.

**Note:** piping to `head` does NOT bound a `-l`/`-rl` scan. A producer that matches nothing never writes, so it never receives `SIGPIPE` and runs to completion across the whole disk.

**Escape hatch** (a genuinely necessary whole-disk scan):

```bash
MUST_SCAN_ROOT_BECAUSE="explain why"; grep -rl x /
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    root_recursion_guard:
      enabled: true
      priority: 13
```

---

#### long_running_command_guard

| Property       | Value                        |
| -------------- | ---------------------------- |
| **Config key** | `long_running_command_guard` |
| **Priority**   | 40                           |
| **Type**       | Blocking (opt-in)            |
| **Event**      | PreToolUse                   |
| **Scope**      | Main thread only             |

**Description:** A foreground Bash call blocks the session: messages from the owner and from other agents wait until it ends. This guard denies a foreground call that looks long and gives the exact `run_in_background` form, with a pointer to the Monitor tool for waiting on a condition. Judgement is by command shape; nothing is measured. Ships **off**; enable it per project. While the usage spawn cutoff is active (`usage_spawn_cutoff`), it allows a long command in the foreground with an advisory naming the cutoff instead, because the cutoff refuses `run_in_background`. **Code Mode:** a Bash call made from a REPL script (`tool_use_id` starting `repl_`) is never denied, because `tools.Bash` refuses `run_in_background`; it is allowed with an advisory to await the command with `.timeout(ms)`, so it moves to the background at the timeout. A permission-asking mode can still hold the call until its script ends (up to 600 s).

**Denied** (main thread, foreground only):

- `R-LONG-RUNNING-TIMEOUT` — a `timeout N` wrapper with N above `threshold_seconds`. The timeout is the tell that the command is long.
- `R-LONG-RUNNING-WAIT-LOOP` — an `until`/`while` loop that sleeps, including inside `bash -c '...'`.
- `R-LONG-RUNNING-SLEEP` — `sleep N` with N above the threshold.
- `R-LONG-RUNNING-SLOW-COMMAND` — a known-slow program: test suites, `llm_qa.py`, builds, installs, `gh run watch`.

**Advisory** — `R-LONG-RUNNING-NO-TIMEOUT`: a program on neither the slow nor the fast list, run with no timeout. Never a deny.

**Never judged:** a call made with `run_in_background: true`; a command ending in a lone `&`; a `timeout` at or below the threshold (the short explicit bound); sub-agent Bash calls; short commands such as `git status`, `ls`, `cat`, `grep`, `git log`, a quick `gh` read; text bash treats as data (commit messages, `echo` arguments, heredoc bodies); a Code Mode REPL call is never denied (advisory only, see the description).

**Opt out** for one call that must block, naming why: `MUST_RUN_FOREGROUND_BECAUSE="reason"; <command>`. A placeholder reason is not honoured.

| Option                | Default | Meaning                                                            |
| --------------------- | ------- | ------------------------------------------------------------------ |
| `mode`                | `deny`  | `deny`, `advise` (allow with guidance) or `off`                    |
| `threshold_seconds`   | `30`    | A `timeout` or `sleep` above this is a finding                     |
| `extra_slow_patterns` | `[]`    | Regexes added to the slow list, matched against `<program> <args>` |
| `extra_fast_programs` | `[]`    | Program names added to the fast list (silences the advisory)       |

The built-in fast list (`DEFAULT_FAST_PROGRAMS`) covers `git`, `gh`, `ls`, `cat`, `grep`, `rg`, `jq`, `awk`, `hooks-daemon`, `mkplan.bash`, `pingbus` and similar. `git` is fast for its local verbs (`status`, `log`, `diff`, `add`, `commit`, `merge`, ...) but still draws the advisory for `clone`, `fetch`, `pull`, `push`, `gc`, `fsck`, `submodule`, `lfs`, `repack` and `prune`, even if `git` is listed in `extra_fast_programs`. The fast list never weakens a deny: a `timeout` above the threshold, `sleep`, a wait loop or a slow command is denied whatever program it wraps.
| `exempt_patterns` | `[]` | Regexes matched against the whole command; a match is never judged |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    long_running_command_guard:
      enabled: true
      priority: 40
      options:
        mode: deny
        threshold_seconds: 30
```

---

#### self_matching_process_probe

| Property       | Value                         |
| -------------- | ----------------------------- |
| **Config key** | `self_matching_process_probe` |
| **Priority**   | 17                            |
| **Type**       | Blocking                      |
| **Event**      | PreToolUse                    |

**Description:** Blocks a liveness probe whose literal pattern matches the argv of the shell running it. The Bash tool runs every command through `bash -c "<command>"`, so the pattern searched for is always on the searching shell's own command line — `pgrep -f` finds that shell every time and reports "still running" for ever. A reported incident lost a whole night to exactly this, and two hand-run checks with the same pattern confirmed the wrong answer.

**Blocked** — the pattern matches this command's own argv:

- `pgrep -f "<literal>"`, `pgrep -af '<literal>'`
- `pkill -f <literal>`, `pgrep -f <literal> | xargs kill` (both signal the shell that asked)
- `ps aux | grep "<literal>"` with no self-exclusion

Denied wherever it appears, not only inside a loop: an advisory in a background waiter is read by nobody.

**Also blocked** — `R-WAIT-ON-WRAPPER-PID`, a wait on a wrapper's `$!`:

- `setsid ./job.bash & kill -0 $!` — `$!` is `setsid`'s pid, and setsid forks and exits at once, so the wait ends immediately and reports the job finished
- Advisory (not denied) for `nohup sh -c`, `nohup bash -c`, `timeout` and `env sh -c`: whether those hand the pid on or keep it turns on what they were asked to run, which the command text does not say
- Remedies: a pidfile the job writes itself (`nohup sh -c './job.bash > run.log 2>&1 & echo $! > job.pid' &`), `pgrep -P <wrapper-pid>` once to resolve the child, or waiting on a log marker
- Never flagged: `./job.bash & pid=$!` (no wrapper), `nohup ./job.bash & pid=$!` and `env VAR=1 ./job.bash & wait $!` (both exec in place), `setsid -w ./job.bash & wait $!` (`-w` makes the wrapper outlive the job)

**Allowed** — these are the fixes:

- `until grep -q "PLAY RECAP" run.log; do sleep 10; done` — wait on the artefact; a log marker cannot match the waiter
- Better still, do not poll: a `run_in_background` task is tracked by the harness, which notifies on completion
- `pgrep -f '[p]rovision.bash'` — the bracket trick
- `pgrep -x <name>` — matches the process name, and the waiting shell is named `bash`
- `kill -0 "$pid"` / `ps -o pid= -p "$pid"` with a real captured pid
- `ps aux | grep foo | grep -v grep`

**Advisory, never blocking:** `R-UNBOUNDED-LIVENESS-LOOP` for a `while`/`until` wait on a process with a sleep-only body and no cap (a `run_in_background` call has a time limit only in unattended sessions), and `R-PGREP-UNRESOLVED-PATTERN` for a pattern built by expansion, which the daemon cannot read.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    self_matching_process_probe:
      enabled: true
      priority: 17
```

---

#### pipe_blocker

| Property       | Value          |
| -------------- | -------------- |
| **Config key** | `pipe_blocker` |
| **Priority**   | 15             |
| **Type**       | Blocking       |
| **Event**      | PreToolUse     |

**Description:** Blocks piping expensive commands to `tail` or `head`, which causes information loss. If the needed data is not in those truncated lines, the entire expensive command must be re-run. Recommends redirecting to a temp file instead.

**What it allows:**

- Filtering commands piped to tail/head (`grep`, `awk`, `jq`, `sort`, `uniq`, etc.)
- Direct file operations (`tail -n 20 file.txt`)
- `tail -f` (follow mode) and `head -c` (byte count)

**Cannot decide:** a producer on neither the whitelist nor the blacklist (for example `my_report --all | tail`) is allowed with an advisory naming `bin/echd-capture` (if it is expensive) and `extra_whitelist` (if it is cheap, to stop the advisory), but only when no blacklisted command is named anywhere in the command. Each word is checked as written, as its basename and with a glued `-m` removed, in every statement, substitution, `-c` body, here-string and heredoc body, except a quoted-delimiter heredoc body that reaches only a markdown file or a git/gh message, or that a text reader (`cat`, `grep`, `wc`) prints to stdout. If one is found, the pipe is blocked on it, whatever wrapper hides it (`unbuffer pytest | tail`). Also blocked: a known expensive producer feeding the pipe, including through a wrapper or runner; prose-shaped matches; and pipes fed by a whole loop, `if`, `case` or group. Every pipe is judged, and a single `&` ends a statement. An expensive command on no list only warns; add it to `extra_blacklist` to block it. An entry is matched against every word and its basename, so `'^run_all\.sh(\s|$)'` covers the script at any path and under `bash`. See release note 031 for the full rule.

**Example trigger:**

```bash
npm test | tail -n 20
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    pipe_blocker:
      enabled: true
      priority: 15
```

**Options:**

| Option            | Type        | Default | Description                                                                                                                                     |
| ----------------- | ----------- | ------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| `extra_whitelist` | `list[str]` | `[]`    | Additional regex patterns for commands that are CHEAP to re-run and may therefore be piped to `tail`/`head`. Matched case-insensitively.        |
| `extra_blacklist` | `list[str]` | `[]`    | Additional command substrings that must NEVER be piped to `tail`/`head`, even if a whitelist pattern would otherwise have allowed them through. |

`extra_whitelist` is the option the block message itself tells you to set, so it is the usual reason to configure this handler at all:

```yaml
handlers:
  pre_tool_use:
    pipe_blocker:
      enabled: true
      options:
        extra_whitelist:
          - "^my-fast-tool"      # cheap to re-run, safe to truncate
        extra_blacklist:
          - "terraform plan"     # expensive, never truncate
```

---

#### dangerous_permissions

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `dangerous_permissions` |
| **Priority**   | 15                      |
| **Type**       | Blocking                |
| **Event**      | PreToolUse              |

**Description:** Blocks `chmod 777` and `chmod a+rwx` commands that create security vulnerabilities by allowing anyone to read, write, and execute files. Suggests correct permission values (755 for directories, 644 for files, 600 for secrets).

**Example trigger:**

```bash
chmod 777 /var/www/html
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    dangerous_permissions:
      enabled: true
      priority: 15
```

---

#### github_auto_close_keywords

| Property       | Value                        |
| -------------- | ---------------------------- |
| **Config key** | `github_auto_close_keywords` |
| **Priority**   | 18                           |
| **Type**       | Blocking (non-terminal)      |
| **Event**      | PreToolUse                   |

**Description:** Denies a `git commit` / `git merge -m` / `git tag -m` — or a `gh pr create` / `gh pr edit` body — whose message contains a GitHub **auto-closing keyword reference**: one of the nine documented keywords (`close`, `closes`, `closed`, `fix`, `fixes`, `fixed`, `resolve`, `resolves`, `resolved`; case-insensitive, optional colon) followed on the **same line** by an issue reference (`#N`, `GH-N`, `owner/repo#N`, or a full issue/PR URL). Such a reference auto-closes the issue the moment the commit reaches the default branch (or the PR merges), and GitHub offers no repository-side switch to disable it. Agents write these forms accidentally ("Fixes #123" reads as changelog prose), so the guard sits at the source.

**Scanning is scoped to the message-bearing segment** (from the `git commit|merge|tag` or `gh pr create|edit` token onward within its `&&`/`||`/`;` segment), so reading is never blocked — `grep 'fixes #12' notes.txt && git commit -m 'clean'` is allowed. Heredoc and `$(cat ...)` shapes inside the segment are still caught.

**All message routes are checked:** inline `-m`/`--message` values, `gh pr` `--body`/`-b` values, and the content of a `-F <file>` / `--file=<file>` / `--body-file <file>` scratch file, read at check time (decoded with replacement, capped at 64 KiB). A missing, unreadable, binary or oversized file is allowed through — the command fails on its own. `-t`/`--template` is not a message source and is ignored.

**Not matched:** the keyword alone (`fixes the race condition`), a bare `#N` without a keyword, a keyword and reference on different lines, `git log --grep=fixes`, and `gh issue close` (a deliberate, different act).

**Rewrite instead:** `Addresses #123`, `Refs #123`, `See #123` — GitHub links these but does not close.

**No escape hatch — by design.** The only legitimate reason to want an auto-closing message is a project whose workflow deliberately uses closing keywords, and that project should set `enabled: false` (or `mode: warn`) instead. A per-command `MUST_..._BECAUSE` hatch existed briefly and was removed: it would normalise bypassing the guard one commit at a time.

**Options:**

| Option | Values          | Default | Description                         |
| ------ | --------------- | ------- | ----------------------------------- |
| `mode` | `block`, `warn` | `block` | `warn` allows with advisory context |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    github_auto_close_keywords:
      enabled: true
      priority: 18
      options:
        mode: block
```

---

#### git_message_backtick

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `git_message_backtick` |
| **Priority**   | 20                     |
| **Type**       | Blocking               |
| **Event**      | PreToolUse             |

**Description:** Blocks an unescaped backtick inside a **double-quoted** `-m`/`--message` value on `git commit` or `git tag`. Bash performs command substitution inside double quotes, so the backticked span is **executed** and its stdout replaces the text. The commit still succeeds, which is what makes the loss silent — a commit in this repository lost a phrase from its body exactly this way, and the stray `fatal:` on the terminal read as git rejecting the commit rather than as bash running a command nobody asked for.

`git tag` is covered because `git tag -a vX.Y.Z -m "..."` is the form the release process itself uses, so the corruption path is live on the release route.

**Options:** none.

**Always allowed** — none of these substitute:

| Form                                       | Why it is safe                               |
| ------------------------------------------ | -------------------------------------------- |
| `git commit -m 'text with \`backticks\`'\` | Single quotes suppress substitution entirely |
| `git commit -F <file>`                     | The message never passes through the shell   |
| `git commit -m "see \\\`cmd\\\` output"\`  | A backslash-escaped backtick is literal      |

**Not matched:** `$(...)`. It substitutes identically, but unlike a backtick it has a legitimate deliberate use in a message (`git commit -m "Release $(cat VERSION)"`). Backticks in a message are essentially always markdown that was meant to be single-quoted.

**Scope:** this handler covers the *corruption* half only. A **dangerous** command inside the backticks is already denied by command-position matching, substitutions included, in [`destructive_git`](#destructive_git) and its siblings, which run at a lower priority and give the more useful reason.

**Example trigger:**

```bash
git commit -m "pipe_blocker now allows `git branch`, so the form holds"
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    git_message_backtick:
      enabled: true
      priority: 20
```

---

#### write_clobber_guard

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `write_clobber_guard`   |
| **Priority**   | 16                      |
| **Type**       | Blocking (non-terminal) |
| **Event**      | PreToolUse              |

**Description:** Denies a `Write` to a file that already exists and that the session has not `Read`. `Write` replaces a file's entire contents, so an agent writing blind destroys content it cannot describe — it could not report the loss even afterwards.

**Never blocked:** creating a new file; rewriting a file read or written earlier in the same session; any `Edit` (a targeted replacement of known text, not a whole-file overwrite).

**The remedy is one call:** `Read` the file and retry, or use `Edit`. There is deliberately **no escape hatch** — not for Plan 00259's reason (irreversibility) but because none is needed: a `Read` actually removes the hazard, whereas a typed justification would only declare it acceptable.

**Why it exists.** The `Write` tool documents *"Overwriting an existing file you haven't Read will fail."* Measured under `bypassPermissions`, it does not — an unread file was clobbered and its contents destroyed, reproduced both inside and outside the project. In other permission modes the approval prompt is a real net, so this closes a gap specific to unattended operation. This handler restores a documented contract rather than adding a new rule.

**Why reads and not sizes.** The natural design is to generalise [`plan-shrink-without-journal`](#plan_qa_edit) and block a write that loses many bytes. The incident that motivated this handler defeats that: the clobbering `Write` made the file **bigger** (58 → ~67 lines). The hazard is replacement without knowledge, not shrinkage.

**Non-terminal by design.** The handler ALLOWs on its common path (recording a read), and a terminal ALLOW ends the dispatch chain, disabling every handler behind it. The chain merges most-restrictive-wins, so a non-terminal DENY still denies.

**Not covered:** Bash-mediated writes (`>`, `>>`, `tee`, heredoc) — that surface belongs to the shared bash-write-target work, not here.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    write_clobber_guard:
      enabled: true
      priority: 16
```

---

#### artifact_publish_blocker

| Property       | Value                      |
| -------------- | -------------------------- |
| **Config key** | `artifact_publish_blocker` |
| **Priority**   | 14                         |
| **Type**       | Blocking (terminal)        |
| **Event**      | PreToolUse                 |

**Description:** Blocks publishing an artefact. The `Artifact` tool renders a local file to a page hosted on claude.ai and returns a URL. The page starts private, but it lives **outside** the project: the repository cannot audit what left it, and deleting the artefact later does not un-share a link somebody has already opened. Whether content leaves is the user's decision, so an agent may not make it.

**What it matches:** any `Artifact` call that would create or update a hosted page — an absent `action` (which means publish), `action: "publish"`, or passing `url` to update an existing page. An **unrecognised** action is treated as publishing rather than allowed, so an added action cannot silently open a hole.

**Always allowed:** `action: "list"`. Enumerating existing artefacts discloses nothing new.

**Options:**

| Option           | Values         | Default | Description                                                                                                              |
| ---------------- | -------------- | ------- | ------------------------------------------------------------------------------------------------------------------------ |
| `source_disable` | `true`/`false` | `false` | Plan 00293: also keep `.claude/settings.json` at `"enableArtifact": false`, removing the tool at source for new sessions |

**`source_disable` (opt-in, ships off):** for a project that never wants the Artifact tool at all. On the first PreToolUse event after a daemon start, the handler ensures the project's `.claude/settings.json` carries `"enableArtifact": false` — the documented Claude Code switch (honoured in project settings from Claude Code v2.1.242; once any file sets it false, no file can turn it back on) that removes the tool and its multi-thousand-token schema from every **new** session. The write is additive (other keys preserved), idempotent (no write when already `false`), atomic, and takes a one-shot backup at `settings.json.bak.pre-artifact-source-disable` before the first rewrite; failures are logged, never raised. The call-time deny stays as the in-session backstop, since settings are read only at session start. Note the trade: a new session also loses the allowed `list` action, because the whole tool is gone.

**No escape hatch — by design.** Unlike [`git_stash`](#git_stash), this handler accepts no `MUST_..._BECAUSE` declaration. Those hatches cover actions whose consequences stay inside the repository; publishing leaves it. An agent able to type its own justification would have self-authorised disclosure, which is the precise thing this guard exists to prevent — the same reasoning behind `delete-branch` never deleting unproven work, whatever its caller declares.

**Not covered:** a human publishing through the claude.ai UI. The daemon sees tool calls, not browser clicks — the same honest limitation [`ancestry_preserving_merge`](#ancestry_preserving_merge) records about the GitHub merge button. This handler also does not scan artefact **content**; that is [`sensitive_content`](#sensitive_content)'s job and it already ran when the file was written.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    artifact_publish_blocker:
      enabled: true   # default; only a HUMAN should set this to false
      priority: 14
      options:
        source_disable: true  # opt-in: also write enableArtifact:false to .claude/settings.json
```

---

#### usage_pause_tool_gate

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `usage_pause_tool_gate` |
| **Priority**   | 9                       |
| **Type**       | Blocking (terminal)     |
| **Event**      | PreToolUse              |

**Description:** While a session is usage-paused (see `usage_pause_gate`), the main thread may use only `CronList`, `CronDelete`, `CronCreate`, `ToolSearch` (the cron tools are deferred; it loads them), `SendMessage` and `TaskStop`. Any other tool, including starting a new subagent, is denied AND the turn is halted (`continue: false` with a `stopReason`), so a turn already running stops at its next tool call (`R-USAGE-PAUSE-TOOL`). A session that crosses its ceiling without a new prompt is paused here too, by its next tool call, from the main thread or a subagent: the next main-thread call is refused WITHOUT a halt and carries the full directive, and only later calls halt. A subagent's own calls are never denied or halted (in-flight subagents finish; the directive tells the main thread to wind them up). Inert unless a pause record is live or a ceiling is reached; fails open on any read error.

**Options:** none.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    usage_pause_tool_gate:
      enabled: true   # default
      priority: 9
```

---

#### usage_spawn_cutoff

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `usage_spawn_cutoff` |
| **Priority**   | 10                   |
| **Type**       | Blocking (terminal)  |
| **Event**      | PreToolUse           |

**Description:** A softer tier below the usage pause (Plan 00479 Task 7.1, `R-USAGE-SPAWN-CUTOFF`). Once either subscription window (5-hour or 7-day) is at or above its spawn cutoff, a main-thread call that starts new parallel work is denied: `Agent`/`Task`, `Workflow`, and `Bash` with `run_in_background: true`. Foreground Bash and every other tool are allowed, the turn is not halted, and running sub-agents are never touched. The deny names the window, its percentage and the threshold, and tells the main thread to wind up: let running sub-agents finish and harvest them, commit and push, journal. The status line shows `🧵 no spawns 5h 98%` while it is active.

**With `long_running_command_guard`:** while the cutoff is active, that guard allows a long foreground command with an advisory naming the cutoff, instead of sending it to `run_in_background`, so the two never send the agent in a circle. The cutoff's background-Bash deny says so.

**Stands down:** when the handler itself is off (its `enabled: false`, or excluded by the event's tag filters), which also hides the status-line marker; under the owner's `usage-pause clear` override; for a window whose host `usage_ceiling` is at or below its cutoff (the pause owns that window); on a reading older than 15 minutes, past its reset, or absent; and on any read failure (fails open).

**Options:** none on the handler. The thresholds are the top-level `usage_spawn_cutoff` block (`enabled`, default true; `five_hour` and `seven_day`, default 97; `threshold_percent` for both), and a `hosts:` entry may carry its own `usage_spawn_cutoff` block, which replaces the top-level one for matching hosts (the first matching entry that has one wins).

**Config example:**

```yaml
handlers:
  pre_tool_use:
    usage_spawn_cutoff:
      enabled: true   # default
      priority: 10

usage_spawn_cutoff:
  five_hour: 95
  seven_day: 95

hosts:
  laptop:
    usage_spawn_cutoff:
      enabled: false   # no cutoff on this host
```

---

#### subagent_cron_delete_blocker

| Property       | Value                          |
| -------------- | ------------------------------ |
| **Config key** | `subagent_cron_delete_blocker` |
| **Priority**   | 14                             |
| **Type**       | Blocking (terminal)            |
| **Event**      | PreToolUse                     |

**Description:** Blocks `CronDelete` when the caller is a **subagent**. A session cron belongs to the coordinator's session — the session that created it, and the one left without coverage when it goes. The failsafe recovery cron is the case that motivated this: deleting it strands a still-live coordinator with no recovery path, and the loss is silent until the next stall.

**What it matches:** `CronDelete`, and only inside a subagent. The role test is the handler's `scope`, not a check it performs itself, so reaching it at all already establishes the caller.

**Always allowed:** `CronCreate` and `CronList` (creating is noisy at worst, listing is a read), and the coordinator's own `CronDelete` — which is untouched.

**Deliberately wider than "the failsafe cron".** `session_crons` is delivered to `Stop`, not to `PreToolUse`, so at deletion time the daemon holds an opaque cron id and cannot tell which cron is meant. A rule naming one cron would be guessing at which it had.

**Options:** none.

**If you are a subagent and a cron looks wrong:** name the id and your reasoning in your report to the coordinator, and let it decide. If failsafe ticks are waking you with nothing to do, the tick is the thing to fix — say so — not the safety net.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    subagent_cron_delete_blocker:
      enabled: true   # default
      priority: 14
```

---

#### subagent_worktree_write_guard

| Property       | Value                           |
| -------------- | ------------------------------- |
| **Config key** | `subagent_worktree_write_guard` |
| **Priority**   | 14                              |
| **Type**       | Blocking (terminal)             |
| **Event**      | PreToolUse                      |

**Description:** Blocks a **subagent's** `Write`, `Edit` or `NotebookEdit` whose target is in a different checkout of the repository than the linked git worktree the subagent works in: a sibling worktree, or the main working tree. Such edits surface uncommitted in a branch nobody on the task owns, and the next agent to land that branch commits them under the wrong branch's name.

**What it matches:** the subagent's `cwd` is inside a linked worktree of repository R, and the target file (symlinks resolved, relative paths read against `cwd`) is inside another checkout of R. The role test is the handler's `scope`, not a check it performs itself.

**Always allowed:** the coordinator (main thread), a subagent whose `cwd` is the main working tree, writes in the subagent's own worktree, writes outside the repository (see `project_containment`) and writes in a different repository. A worktree nested inside the main tree (`untracked/worktrees/X`) belongs to itself, not to the main tree.

**How membership is decided:** from git's own markers (the nearest `.git` directory or file above the path, and the `commondir` a linked worktree carries), never from directory-name prefixes. No subprocess runs. Anything unreadable allows, with a debug log.

**Options:** none.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    subagent_worktree_write_guard:
      enabled: true   # default
      priority: 14
```

---

#### git_stash

| Property       | Value                                        |
| -------------- | -------------------------------------------- |
| **Config key** | `git_stash`                                  |
| **Priority**   | 20                                           |
| **Type**       | Blocking (deny mode) or Advisory (warn mode) |
| **Event**      | PreToolUse                                   |

**Description:** Blocks (or, in `warn` mode, advises against) git stash creation commands. Stashes get forgotten, lost, and block `git pull`. Use `git commit -m 'WIP: ...'` instead — WIP commits are acceptable.

**Options:**

| Option | Values         | Default | Description                                                       |
| ------ | -------------- | ------- | ----------------------------------------------------------------- |
| `mode` | `deny`, `warn` | `deny`  | `deny` hard-blocks stash creation; `warn` allows with an advisory |

- **`deny`** (default) -- Blocks `git stash`, `git stash push`, `git stash save`. This is the shipped default; a stash is not a safe place to leave work.
- **`warn`** -- Allows the command through with an advisory warning suggesting alternatives.

**No override:** a stash is work outside every branch, so no comment or command prefix lifts the block in deny mode. Commit the work to a branch instead.

**Always allowed:** `git stash pop`, `git stash apply`, `git stash list`, `git stash show` (recovery/query operations). Note that `git stash drop` and `git stash clear` are blocked by [`destructive_git`](#destructive_git), not by this handler.

**Example trigger:**

```bash
git stash
git stash push -m "temp changes"
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    git_stash:
      enabled: true
      priority: 20
      options:
        mode: "deny"  # default; use "warn" for advisory-only
```

---

#### detached_head_commit_guard

| Property       | Value                        |
| -------------- | ---------------------------- |
| **Config key** | `detached_head_commit_guard` |
| **Priority**   | 20 (Safety band)             |
| **Type**       | Blocking (terminal)          |
| **Event**      | PreToolUse                   |
| **Rule ID**    | `R-GIT-COMMIT-DETACHED-HEAD` |

**Description:** Blocks a commit-producing git command while the worktree it runs in has a detached HEAD: `commit`, `merge`, `cherry-pick`, `revert`, `am`, `pull`, `rebase`, `update-ref HEAD`, and `commit-tree` when the same command also moves a ref. A commit on a detached HEAD belongs to no branch, so nothing names it and no pool counts it. Create a branch first (`git switch -c <name>`; it counts in the branch pool), and if the pool is full, clean up merged or no-value branches first.

Only the command shape is judged: `git` must be the command that runs (after `sudo`, `env X=1`, `command`, `nice`, `timeout N` or any other command wrapper the daemon recognises), so text that names a git command (`echo git commit`, a commit message, a grep pattern) never triggers it.

**Options:** none.

**Always allowed:** read-only detached use (status, log, diff, a test run), `--dry-run` and `--help`/`-h` forms that write no commit, a `git switch -c` or `git checkout -b` earlier in the same `&&` chain and directory, `rebase --abort/--quit`, `rebase <upstream> <existing-branch>`, and the commands of an operation in progress (`CHERRY_PICK_HEAD`, `REVERT_HEAD`, `MERGE_HEAD`, a rebase) which exempt only that operation's own commands. A bisect exempts nothing. A directory that cannot be placed or read is not judged.

**Example trigger:**

```bash
git switch --detach && git commit -m "work"
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    detached_head_commit_guard:
      enabled: true
      priority: 20
```

---

#### ancestry_preserving_merge

| Property       | Value                       |
| -------------- | --------------------------- |
| **Config key** | `ancestry_preserving_merge` |
| **Priority**   | 19                          |
| **Type**       | Blocking                    |
| **Event**      | PreToolUse                  |

**Description:** Owner rule (issue #629), on by default: history is kept as it happened, and work reaches the default branch only as a merge commit. Blocks:

- squash/rebase merges: `git merge --squash`, `gh pr merge --squash`, `gh pr merge --rebase`;
- local squash routes: a `git rebase` that rewrites its todo list (`--autosquash`, a scripted `GIT_SEQUENCE_EDITOR` / `-c sequence.editor`, `--exec`), `git commit --fixup`/`--squash`, `git reset --soft`/`--mixed` to an older commit followed by a commit, and a bare `git reset --soft` on the default branch;
- fast-forward landings (blocked) while the default branch is checked out: `git merge --ff-only`, `git merge --ff`, a plain `git merge` that would fast-forward, `git pull --ff-only <remote> <branch>`;
- a `git push` whose new first-parent commits on the default branch include a non-merge commit, except the root commit, a commit touching only the plan directory, and the daemon's own regenerated CLAUDE.md commit;
- re-applied commits while the default branch is checked out: `git cherry-pick`, `git rebase`, and a rebasing `git pull` (`--rebase`, `-r` or `pull.rebase`);
- forge settings that linearise history: `gh repo edit --enable-squash-merge`/`--enable-rebase-merge`, and a `gh api` write switching on `allow_squash_merge`, `allow_rebase_merge`, `required_linear_history` or `allow_force_pushes`. The companion SessionStart advisory `forge_settings_advisor` names any of these already on (read through `gh api`, cached for a day, silent and logged when `gh` is unavailable).

**Options:**

| Option                 | Values          | Default | Description                                                                                                                        |
| ---------------------- | --------------- | ------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `allow_direct_commits` | `true`, `false` | `false` | `true` lets the push guard pass direct commits to the default branch. Switch on only with the owner's approval for this repository |

**No escape hatch.** `allow_direct_commits` re-enables direct commits only; squash, rebase merges and fast-forward landings stay blocked.

**A repository that never uses pull requests** is what `branches.mode: single-branch` is for: it lets direct pushes to the default branch through and declares there are no feature branches. `allow_direct_commits` is the narrower switch. Either is the owner's decision. At a new session `forge_settings_advisor` names a repository whose recent history is mostly direct commits, before its next push is refused.

**Always allowed:** `git merge --no-ff`, `gh pr merge --merge`, `git rebase` and `git cherry-pick` on your own topic branch, `--ff-only` on any other branch, and syncing the default branch with its own remote copy (`git pull --ff-only`, `git merge --ff-only origin/main`).

**Not covered:** a squash or rebase merge performed through the GitHub web UI. The daemon sees tool calls, not browser clicks, which is why `forge_settings_advisor` checks the settings themselves.

**Example trigger:**

```bash
git merge --squash feature-branch
git rebase --autosquash main
git merge --ff-only feature-branch   # on main: blocked
git push origin main                 # with a direct code commit on main
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    ancestry_preserving_merge:
      enabled: true
      priority: 19
      options:
        allow_direct_commits: false  # owner's approval only; the handler only blocks (no mode option)
```

---

#### merge_to_main_approval

| Property       | Value                    |
| -------------- | ------------------------ |
| **Config key** | `merge_to_main_approval` |
| **Priority**   | 20                       |
| **Type**       | Blocking                 |
| **Event**      | PreToolUse               |

**Description:** Makes a human's approval of the parent-to-main merge a REAL, configurable gate instead of a sentence in `Worktree.core.md` nobody enforces (Plan 00367). With `worktree.merge_to_main_requires_human_approval: true`, a `git merge <branch>` (or `gh pr merge`) run in the MAIN checkout while it is on the default branch is denied until a human has approved that branch. A merge run inside a linked worktree (child into parent) is never gated -- that is the automatic half of the worktree workflow.

**Fires when:** the key is true, the command is a `git merge`/`gh pr merge` (not `--abort`/`--continue`/`--quit`) or a `git pull <remote> <branch>`, and the shell's cwd is a MAIN checkout currently on its default branch. A `git merge` whose branch is not in the command text (`... | xargs git merge`, or a bare `git merge` of the upstream) is gated under the key `unnamed-branch`. A pull naming no branch, or naming the default branch itself (`git pull origin main` on `main`), is an ordinary update and is not gated. A merge named inside a quoted string (`echo 'git merge x'`) IS matched, because the shell runs the same text in `bash -c "git merge x"`. With the key false (the shipped default) the handler never matches and the parent-to-main merge happens once verification passes.

**The human's route:** run `hooks-daemon approve-merge <branch>`, which records a one-shot marker under the daemon's untracked directory (`untracked/merge-approvals/<branch>.approved`) that the very next merge of that branch consumes. Approving one branch does not approve another, and an approval left unconsumed because the key is off is noted by the command.

**Config example:**

```yaml
worktree:
  merge_to_main_requires_human_approval: true   # default false

handlers:
  pre_tool_use:
    merge_to_main_approval:
      enabled: true
      priority: 20
```

---

#### human_approval_check

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `human_approval_check` |
| **Priority**   | 21                     |
| **Type**       | Blocking (terminal)    |
| **Event**      | PreToolUse             |

**Description:** In a session holding a teamchat seat as coordinator, a `git push`, a branch, ref or worktree delete, a world-writable `chmod` or a merge into main needs a cited questions-room line a declared human of the team sent (Plan 00634, `R-HUMAN-APPROVAL-MISSING`). The cite is a trailing comment on the command's last line: `git push origin x  # human-approval team=<team> id=<$event-id>`. A peer agent's line never counts. The cite is checked with `teamchat verify <id> --room questions --team <team>`.

**Disabled by default** (pending the owner's review of coordinator-level behaviours). Enable it with `enabled: true`; until then it never fires.

**Fires when:** the handler is enabled, the mode is not `off`, the payload carries a teamchat runtime, the command names one of those acts, and the seat is armed: a main thread whose seat is coordinator in some team or whose role cannot be read (with `coordinator_seats_only: true`), or any main-thread seat (with it false). A sub-agent is armed only when a held seat is declared coordinator, and is judged as that seat. A session with no team seat never probes and never changes. A merge whose current branch cannot be read counts as a merge into main; `gh pr merge` always does. Only forced branch deletes are detected (`branch -D`, `update-ref -d`), and the permission act is the world-writable `chmod` only.

**Options:** `mode` (`off` | `advise` | `block`, default `advise`): `advise` allows with the refusal as context, `block` denies. `coordinator_seats_only` (default `true`). Binding switches, all off by default (owner question O4): `require_question` (the line must answer a `Q<n>`), `max_line_age_seconds` (`null` or 1 to 2592000), `single_use_cites` (each cite passes once per act class, recorded in the daemon's untracked directory; the record is bounded at 256 KiB by evicting its oldest entries, which makes those cites usable again, so pair it with `max_line_age_seconds` for a hard bound).

**`advise` is annotation only**: it allows every refusal, so it protects nothing. The `verify` contract is the one fedora-desktop's peer seat relayed for issue 369, not yet checked against a live teamchat; an answer off that contract refuses.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    human_approval_check:
      enabled: true # off by default
      priority: 21
      options:
        mode: advise
        coordinator_seats_only: true
```

---

#### host_seat_lane_guard

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `host_seat_lane_guard` |
| **Priority**   | 21                     |
| **Type**       | Blocking (terminal)    |
| **Event**      | PreToolUse             |

**Description:** In a session holding a teamchat seat whose duty is `host` in any team, a test, build, lint or QA command is refused with a message naming the lane: host seats are for deployment and triage, so run it in a worker seat (Plan 00635, owner ruling Q64 D3, `R-HOST-SEAT-LANE`). The lane commands are a short per-language list (test runners, builds, linters, `make` test/build targets, `pre-commit run` and scripts named for tests, QA or lint; not installs, containers or watches) held by the `strategies/lane_commands/` Strategy Pattern domain, read through the shared long-running classifier's wrapper peel. The long tail of wrapper spellings is deliberately not chased.

**Fires when:** the mode is not `off`, the payload carries a teamchat runtime, the main thread's seat has duty `host` in some team (a null or missing duty in another team does not disarm it), or the teamchat probe gave no answer at all (the guard stays armed; the first refusal in a session says so), and the command runs a lane command anywhere in it, including through `sh -c`, wrappers, `timeout` or a trailing `&`. A session with no team seat never probes and never changes; a seat whose duty is null or missing, sub-agents, worker and coordinator seats are untouched.

**Options:** `mode` (`off` | `advise` | `block`, default `advise`): `advise` allows with the refusal as context, `block` denies. `extra_lane_patterns` (list of regexes matched against the peeled `<program> <arguments>`).

**Config example:**

```yaml
handlers:
  pre_tool_use:
    host_seat_lane_guard:
      enabled: true
      priority: 21
      options:
        mode: advise
```

---

#### seat_terminal_wait_guard

| Property       | Value                      |
| -------------- | -------------------------- |
| **Config key** | `seat_terminal_wait_guard` |
| **Priority**   | 21                         |
| **Type**       | Blocking (terminal)        |
| **Event**      | PreToolUse                 |

**Description:** In a session holding a teamchat seat, `EnterPlanMode` is denied (GitHub #843, `R-SEAT-PLAN-MODE`). Plan mode waits for a person at the terminal, and nobody watches a seat's terminal, so it would lock the seat. The deny names the route that reaches a human without blocking: `teamchat ask-human` for a coordinator seat, `teamchat say --to-coordinator` for a worker seat, both when the role cannot be read, and the dispatcher for a sub-agent. `ExitPlanMode` is always allowed, so a seat already in plan mode can leave it. The sibling `seat_permission_prompt_guard` (PermissionRequest) and `ask_user_question_blocker`'s `deny_while_seat_connected` option cover permission prompts and `AskUserQuestion`.

**Fires when:** the tool is `EnterPlanMode`, the payload carries a teamchat runtime, and the session holds a connected seat. If the seat probe gives no answer, the denial is kept only for a session that resolved a seat earlier. A session with no team seat is never touched.

**Options:** none. Opt out with `enabled: false`.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    seat_terminal_wait_guard:
      enabled: true
      priority: 21
```

---

#### project_containment

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `project_containment` |
| **Priority**   | 14                    |
| **Type**       | Blocking              |
| **Event**      | PreToolUse            |

**Description:** Denies a write whose target is named outside the repository root, on both the `Write`/`Edit`/`NotebookEdit` surface and the Bash surface. Every other path rule in the daemon is expressed in repo-relative coordinates, so an out-of-root path escapes all of them at once rather than violating any one of them. Outside the repository nothing is version-controlled, reviewed or durable — a container's temp directory is wiped on restart.

**Bash coverage is exhaustive, not illustrative.** Resolved via `get_bash_write_targets`: `>`, `>>`, `tee`, a heredoc, and `cp`/`mv`/`install`/`dd` destinations. Resolved by this handler's own extraction: `curl -o|--output`, `wget -O|--output-document`, `tar` creating an archive, `mkdir`, `rsync`/`scp` destinations, and any of these nested inside `sh -c "..."` / `bash -c "..."`.

**One gap remains, and it is not closable.** An interpreter one-liner such as `python3 -c "open('/tmp/x','w')"` is not caught, because resolving what it writes means executing it. A clean Bash command is therefore not evidence a write stayed in the repository, only that no recognised shape named a path outside it.

**Output flags are read per command, never generically.** `-o` does not mean "output file" everywhere — `grep -o` is only-matching and takes no argument, so a blind rule would read grep's *pattern* as a destination and deny a command that writes nothing. Likewise `tar -xf` extracts *from* a path and is treated as a read; only a create flag makes the archive a destination.

**The extraction is handler-local, deliberately.** `get_bash_write_targets` exists to answer "what content did this command author", which is why the content linters exclude `cp`/`mv` — a copy relocates bytes it did not write. Containment asks a different question: a file lands outside the repository just as thoroughly whether the command authored it or fetched it. Widening the shared accessor to serve this premise would change the verdicts of 22 dependent handlers.

**Not covered, deliberately:** reading any path; a temp file a program creates for itself at runtime (pytest's `tmp_path`, a package manager's build directory), because a PreToolUse hook receives a command string rather than syscalls; and a target the daemon cannot resolve without executing the command (`> "$OUT"`), which yields no path rather than a guessed one.

**Claude Code's own state directory is allowed** (`$CLAUDE_CONFIG_DIR`, else `~/.claude`) — it is not scratch, and where it is mapped into the bind mount it has the durability this rule protects. Set `allow_claude_home: false` in an environment that does not map it durably. This is independent of `markdown_organization`'s block on `~/.claude/projects/*/memory/*.md`: containment asks whether a path is durable, the memory rule asks whether it is reviewable, and a path can fail the second while passing the first.

**The session scratchpad Claude Code names is allowed** — the per-session directory the harness provisions under the system temp directory and names in every hook payload as `scratchpad_dir`. It is the only place under the temp directory this rule opens, taken from the payload rather than inferred from a path shape, and it is wiped with the session: throwaway files only.

**Sanctioned location:** `untracked/scratch/` — inside the working tree so it survives a container restart, and gitignored so it never reaches review.

**Example trigger:**

```
Write tool targeting /tmp/notes.md
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    project_containment:
      enabled: true
      priority: 14
      options:
        # mode: replace — absolute paths outside the repo a write may target.
        # Empty by default: a declared exemption is a decision, an assumed one
        # is a hole.
        allowed_external_paths: []
        # Allow writes to Claude Code's own state directory. Set false where
        # that directory is not mapped durably.
        allow_claude_home: true
```

---

#### lock_file_edit_blocker

| Property       | Value                    |
| -------------- | ------------------------ |
| **Config key** | `lock_file_edit_blocker` |
| **Priority**   | 10                       |
| **Type**       | Blocking                 |
| **Event**      | PreToolUse               |

**Description:** Blocks direct editing of package manager lock files via Write or Edit tools. Lock files must only be modified through their package manager commands (e.g., `npm install`, `composer update`). Supports 14 lock file types across 8 language ecosystems.

**Protected files:** `composer.lock`, `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `bun.lockb`, `poetry.lock`, `Pipfile.lock`, `pdm.lock`, `Gemfile.lock`, `Cargo.lock`, `go.sum`, `packages.lock.json`, `project.assets.json`, `Package.resolved`

**Example trigger:**

```
Edit tool targeting package-lock.json
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    lock_file_edit_blocker:
      enabled: true
      priority: 10
```

---

#### scratch_unowned_entry

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `scratch_unowned_entry`   |
| **Priority**   | 46                        |
| **Type**       | Blocking (configurable)   |
| **Event**      | PreToolUse                |
| **Rule**       | `R-SCRATCH-UNOWNED-ENTRY` |

**Description:** Every scratch entry is `untracked/scratch/ttl-<limit>/<unix>-<name>`, where `<limit>` is `1m`, `5m`, `60m` or `24h` and `<unix>` is the ten-digit creation time; `bin/hooks-daemon scratch new <name> --ttl <limit>` makes one. A `Write`/`Edit` or Bash write (including `mkdir`) is refused when it would create a new entry outside those four folders, a new entry in one of them without a valid stamp, a new entry already past its limit, or a new entry in a worktree's own scratch when the main checkout's is the one in use. `scratch.sweep.unowned_entry` sets the answer: `block` (default; denies under `R-SCRATCH-UNOWNED-ENTRY`), `advise` (never denies) or `off`. A write inside an existing entry is never refused (it is advised when the entry is past its limit, or is an earlier day's session directory), and `.gitignore` never fires. A Bash command whose destination the scan cannot place is only advised.

An entry that holds a git repository is never deleted by the cleanup. `hooks-daemon scratch remove-clone <path>` deletes one expired clone by name (one directly in `untracked/scratch`, beside the time-limit folders, once nothing in it was written for 6 hours), and only when every commit is held by a live remote or the main checkout, no file would be lost and nothing uses it; `--dry-run` prints the verdict alone. It also takes a clone elsewhere in the project after the same 6 quiet hours, and removes the clone's linked worktrees and submodules with it once each passes the same checks.

**Example trigger** (refused because `notes.txt` carries no `<unix>-` stamp):

```
echo notes > untracked/scratch/ttl-60m/notes.txt
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    scratch_unowned_entry:
      enabled: true
      priority: 46
```

---

#### write_protected_paths

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `write_protected_paths` |
| **Priority**   | 18                      |
| **Type**       | Blocking (terminal)     |
| **Event**      | PreToolUse              |

**Description:** Keeps listed paths read-only for agents. Some files are maintained outside the agent (an infrastructure-as-code run places them, or a human edits them): agents may read them and must never create, change, move onto or delete them. The handler denies `Write`, `Edit` and `NotebookEdit` on a listed path, and a Bash command that authors it (a redirect, `tee`, a heredoc, `sed -i`, `dd of=`), relocates onto it (`cp`, `mv`, `install`, `ln`), or creates, deletes or truncates it (`touch`, `rm`, `unlink`, `truncate`, `: >`). Verbs count only where a command starts or after a wrapper (`sudo`, `xargs`, `git rm`), so `grep rm file` is a read. Moving or deleting a directory that holds a listed file is denied too. A wildcard is denied only when the shell could expand it to a listed file (`*` stays inside one component and skips dotfiles), and a literal `cd` is followed. A destination built from an expansion is judged by its final component, whole. Any other command that names a listed file is denied unless it is known to only read (`cat`, `grep`, `head`, `tail`, `ls`, `diff`, `stat`, `sort`, `awk`, `xxd`, `hexdump`, `column`, `shellcheck`, `git diff`, ...), so `flock ... rm`, `perl -i`, `rsync`, `tar -C`, `find -delete`, `xargs` and `read` loops are caught; a reader used to write (`git diff --output=P`, `sort -o P`) is a write. Brace groups, `for` loops, `bash -c`/`eval` strings, `export F=P; rm $F`, absolute command paths and wrappers are read through to the command they run. A tool that is not a known reader is refused even to read the file, so pipe it (`cat P | tool`); a path that is the value of an input-file option (`--env-file P`, `docker compose -f P`) is a read. Not covered: code inside an interpreter (`python -c`) and hostile respellings, which are out of scope under the careless-agent threat model. The denial says the file is maintained outside the agent and to ask the human for any change. **Cannot decide:** a command the guard cannot read (an unclosed quote, a brace group with too many spellings, shell code nested too deep) under a listed glob with no literal part to look for in it (`**`, `*`) is allowed with an advisory and an `UNKNOWN-VERDICT` log line; text that literally names a listed path still denies. An awk program writing only to string literals (`print > "/tmp/out"`) is judged by its program text; its operands are only read. One writing to a computed destination (`print > FILENAME`, `> $1`) denies when a file operand names a listed path. An operand built from an expansion (`$PWD/protected/x`) counts by its literal part, and always counts under a glob with no literal part. A writing awk program run inside a listed directory also denies. Anything else is allowed with the same advisory. Ships **disabled** and does nothing without `paths`. It guards against an agent's mistake, not against a human or a process running outside Claude Code.

**Options:**

| Option  | Default | Meaning                                                                                                                      |
| ------- | ------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `paths` | `[]`    | Repository-relative globs (`*`, `?`, `**`). Absolute paths and `..` are refused. Matched in a worktree of the repository too |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    write_protected_paths:
      enabled: true
      priority: 18
      options:
        paths:
          - .claude/ccy/ccy.env.local
```

---

#### pip_break_system

| Property       | Value              |
| -------------- | ------------------ |
| **Config key** | `pip_break_system` |
| **Priority**   | 10                 |
| **Type**       | Blocking           |
| **Event**      | PreToolUse         |

**Description:** Blocks `pip install --break-system-packages`, which disables pip's protection against conflicting with the system package manager. This can corrupt the system Python installation and break OS tools. Recommends using virtual environments instead.

**Example trigger:**

```bash
pip install --break-system-packages requests
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    pip_break_system:
      enabled: true
      priority: 10
```

---

#### sudo_pip

| Property       | Value      |
| -------------- | ---------- |
| **Config key** | `sudo_pip` |
| **Priority**   | 10         |
| **Type**       | Blocking   |
| **Event**      | PreToolUse |

**Description:** Blocks `sudo pip install` commands that create system-wide package installations. These conflict with OS package managers and can break system tools. Recommends using virtual environments or `pip install --user` instead.

**Example trigger:**

```bash
sudo pip install requests
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    sudo_pip:
      enabled: true
      priority: 10
```

---

#### host_command_guard

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `host_command_guard` |
| **Priority**   | 10                   |
| **Type**       | Blocking (terminal)  |
| **Event**      | PreToolUse           |

**Description:** Blocks four commands whose reach goes past the project (owner ruling A6 of Plan 00483). A command is judged only when it is the command itself: an `echo`/`grep` argument, a `git commit -m` message and a command the reading cannot place (`--index-url "$INDEX"`) are never denied.

| Rule                   | Command                                                                                          | Verdict                                                              |
| ---------------------- | ------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------- |
| `R-DOCKER-ROOT-MOUNT`  | `docker run -v /:/host` (also `--volume`, `--mount type=bind,source=/,...`, `docker create`)     | Blocked: the container reaches the whole host, past every path guard |
| `R-GH-AUTH-TOKEN`      | `gh auth token`                                                                                  | Blocked: prints the OAuth token into the transcript                  |
| `R-PIP-NON-PYPI-INDEX` | `pip install --index-url <url>` / `-i <url>` / `--extra-index-url <url>` naming a non-PyPI index | **Human only**: the agent stops and asks the human to run it         |
| `R-CRONTAB-REMOVE`     | `crontab -r`                                                                                     | **Human only**: deletes every scheduled job with no undo             |

**What counts as PyPI:** `https://pypi.org/...` and `https://files.pythonhosted.org/...` only. `test.pypi.org`, plain `http://`, `file://` and every other host are not PyPI. `pip install -r requirements.txt` and an index held in a variable are not judged.

**`gh auth token` in a pipe or `$(...)`** (`gh auth token | docker login --password-stdin`, `TOKEN=$(gh auth token)`) hands the value to another command rather than the transcript, and is allowed. A consumer that prints its input (`echo`, `printf`, `cat`, `tee`, `head`, `tail`, `grep`, `sort`, `xargs echo`...) puts it in the transcript, and is denied. A receiver that cannot be identified (a variable) is allowed.

**Always allowed (owner ruling A6):** `git tag -d`, `git reset --keep`, `truncate -s 0`, `rm -rf`. Remote ref deletion (`git push --delete`, in any spelling) is refused as typed under [`destructive_git`](#destructive_git) (`R-GIT-PUSH-DELETE-REMOTE`) and points at `hooks-daemon delete-branch --remote-only <name>`, which deletes only a branch proven against the live remote.

**Options:** none beyond `enabled` and `priority`. No agent-side escape hatch: the human-only rows are lifted only by the human running the command, or by a config edit visible in review.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    host_command_guard:
      enabled: true
      priority: 10
```

---

### Code Quality Handlers

Code quality handlers prevent QA suppression comments and enforce development practices.

#### qa_suppression

| Property       | Value            |
| -------------- | ---------------- |
| **Config key** | `qa_suppression` |
| **Priority**   | 30               |
| **Type**       | Blocking         |
| **Event**      | PreToolUse       |

**Description:** Blocks QA suppression annotations in code written via the Write or Edit tools, across **every supported language**. Suppressions hide real problems and accumulate as technical debt — fix the underlying issue instead.

> **Migration note:** this single handler replaces the former per-language handlers `python_qa_suppression_blocker`, `php_qa_suppression_blocker`, `go_qa_suppression_blocker` and `eslint_disable`. Those config keys no longer exist; a config that still names one fails validation with `Unknown handler '...'`. Delete them and configure `qa_suppression` instead. Language coverage is now added by registering a new strategy (Strategy Pattern), not by adding a handler.

**Blocked annotations, by language:**

| Language              | Blocked annotations                                                     |
| --------------------- | ----------------------------------------------------------------------- |
| Python                | `# noqa`, `# type: ignore`                                              |
| JavaScript/TypeScript | `eslint-disable` inline directives                                      |
| Go                    | `//nolint` directives (golangci-lint)                                   |
| PHP                   | `@phpstan-ignore`, `@psalm-suppress`                                    |
| Java / Kotlin         | `@SuppressWarnings`, `@Suppress`                                        |
| C#                    | `#pragma warning disable`                                               |
| Rust                  | `allow(...)` attributes anywhere in the file (`#[allow]` / `#![allow]`) |

Ruby, Swift and Dart strategies are also registered — see the supported-language table in the project `CLAUDE.md` for the authoritative list.

**Example trigger:**

```python
x = some_func()  # type: ignore
```

**Options:**

| Option          | Type        | Default        | Description                                                                                                                   |
| --------------- | ----------- | -------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `exclude_paths` | `list[str]` | `[]`           | Gitignore-style globs exempting files from scanning. Unioned with `daemon.exclude_paths` and the built-in defaults.           |
| `languages`     | `list[str]` | all registered | Restrict enforcement to specific languages. Empty/unset enforces every registered strategy; falls back to `daemon.languages`. |

**Built-in exclusions:** per-language vendor / build / `node_modules` directories are always skipped. Use `exclude_paths` for fixtures that must legitimately contain suppression annotations, rather than disabling the handler — see [Path Exclusion](#path-exclusion-exclude_paths).

**Config example:**

```yaml
handlers:
  pre_tool_use:
    qa_suppression:
      enabled: true
      priority: 30
      options:
        exclude_paths:
          - "tests/fixtures/**"
```

---

#### comment_changelog

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `comment_changelog` |
| **Priority**   | 31                  |
| **Type**       | Blocking            |
| **Event**      | PreToolUse          |

**Description:** Blocks Write/Edit content that writes HISTORICAL NARRATIVE
into a code comment. A comment describes CURRENT STATE; changelog narrative
belongs in git (the commit message), the project's changelog file, or a
plan's `JOURNAL/` entries. The failure mode is monotonic — nobody deletes
from a comment changelog, so it only ever grows (Plan 00208's field report: a
bash version-marker trailing comment reached 5,645 characters, six releases
deep, and broke the banner that echoed it).

**Blocked (high-precision) signals**, either denies the write:

- `Prior <version>:` / `Previously <version>:` phrasing
- a dated entry (`2026-08-12: ...`)

Both were measured with zero false positives across this project's own
~1,080 source/test files. The proposal originally specified three further
signals as blocking (a version-transition arrow, a changelog verb naming a
version, and two-or-more distinct versioned entries); the same measurement
found each firing on legitimate code — version-processing utilities citing
multiple example versions in their own docstrings, and "removed in vX.Y"
describing an *external* tool's deprecation. All three are **advisory
only** now (still surfaced as context, never block), alongside `Fixed:`/
`Added:`/`Changed:` bullet runs and retrospective phrasing (`used to`, `no longer`, `we switched from`).

**History as RATIONALE is legitimate and is NOT flagged.** A comment may
recount the past when the past is the reason the code looks the way it is
now — e.g. `# Plan 00047: do NOT re-add DISABLE_MOUSE, see...`. The
separating test: an entry keyed by a RELEASE NUMBER is a changelog; an entry
keyed by a FAILURE MODE (a plan number, a bug description) is a rationale.

**No escape hatch** — unlike `comment_size`, changelog content should be
MOVED to git/a changelog file/a plan `JOURNAL/`, never exempted in place.

**Options:**

| Option                | Type        | Default        | Description                                                                                               |
| --------------------- | ----------- | -------------- | --------------------------------------------------------------------------------------------------------- |
| `max_history_entries` | `int`       | `1`            | More than this many distinct dated/versioned entries in one comment triggers the advisory entries signal. |
| `mode`                | `str`       | `block`        | `block` denies a high-precision hit; `warn` downgrades every finding to advisory context.                 |
| `languages`           | `list[str]` | all registered | Restrict enforcement to specific languages.                                                               |
| `exclude_paths`       | `list[str]` | `[]`           | Gitignore-style globs exempting files from scanning. Unioned with `daemon.exclude_paths` and defaults.    |

**Built-in exclusions:** `vendor/`, `node_modules/`, `tests/fixtures/`, `tests/assets/`, `migrations/`, `.venv/`/`venv/`, `build/`, `dist/`. `.md` files are skipped entirely — markdown prose is not a comment. Only the ADDED text is checked on `Edit` (`new_string`) — removing changelog content is never blocked.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    comment_changelog:
      enabled: true
      priority: 31
      options:
        max_history_entries: 1
        mode: block
```

---

#### comment_size

| Property       | Value          |
| -------------- | -------------- |
| **Config key** | `comment_size` |
| **Priority**   | 33             |
| **Type**       | Blocking       |
| **Event**      | PreToolUse     |

**Description:** Caps over-long comments, tiered exactly like `plan-doc-size`
(Plan 00190): only an edit that GROWS an already-over-limit comment can be
denied. Shrinking is silent (always allowed); a same-size edit only advises.
That keeps an over-commented legacy file editable so it can be refactored
down, instead of freezing it. Comment length is mostly a symptom —
`comment_changelog` is the actual defect this project cares about — but a
single comment can still grow unboundedly even without changelog-shaped
phrasing.

**Two independent limits** (either trips it):

- a single comment line longer than `max_comment_line_chars` (default 400)
- a contiguous comment block longer than `max_comment_block_lines` (default 40)

Growth is measured as the aggregate non-doc comment character count in the
edit's touched region (`old_string`/`new_string` for `Edit`; on-disk content
vs. new content for `Write` — `None` for a brand-new file, which always
counts as growth since there is nothing to compare against).

**Docstrings and JSDoc are API documentation, not comments** — exempt from
this handler entirely (still subject to `comment_changelog`).

**Comments are found by text scanning, not a language parser.** A comment
marker inside a string literal can be misread as a comment. A block opener
(`/*`) with no closer later in the content is not a comment, so a glob such as
`"src/*.rs"` cannot swallow the rest of the file; one whose closer does appear
later is still read as a comment up to that closer. An `Edit` is judged on its
`new_string` alone, so an opener whose closer lies outside it is not counted.

**Escape hatch** (in-content, matching the daemon's `MUST_..._BECAUSE`
convention):

```bash
# MUST_EXCEED_COMMENT_SIZE_BECAUSE: verbatim upstream licence text, must not be reflowed
```

**Options:**

| Option                    | Type        | Default        | Description                                                                                            |
| ------------------------- | ----------- | -------------- | ------------------------------------------------------------------------------------------------------ |
| `max_comment_line_chars`  | `int`       | `400`          | Single comment line character limit.                                                                   |
| `max_comment_block_lines` | `int`       | `40`           | Contiguous comment block line-count limit.                                                             |
| `mode`                    | `str`       | `block`        | `block` denies a GROWING breach; `warn` downgrades every finding to advisory context.                  |
| `languages`               | `list[str]` | all registered | Restrict enforcement to specific languages.                                                            |
| `exclude_paths`           | `list[str]` | `[]`           | Gitignore-style globs exempting files from scanning. Unioned with `daemon.exclude_paths` and defaults. |

**Built-in exclusions:** `vendor/`, `node_modules/`, `tests/fixtures/`, `tests/assets/`, `migrations/`, `.venv/`/`venv/`, `build/`, `dist/`.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    comment_size:
      enabled: true
      priority: 33
      options:
        max_comment_line_chars: 400
        max_comment_block_lines: 40
        mode: block
```

---

#### subagent_full_qa_blocker

| Property       | Value                                           |
| -------------- | ----------------------------------------------- |
| **Config key** | `subagent_full_qa_blocker`                      |
| **Priority**   | 32                                              |
| **Type**       | Blocking (terminal)                             |
| **Event**      | PreToolUse                                      |
| **Scope**      | `SUB` (sub-agents only)                         |
| **Default**    | Disabled, and inert until patterns are declared |

**Description:** Denies a full-suite QA run when the caller is a **sub-agent**. The full gate belongs to the coordinator, which merges every ready branch into one integration worktree and runs the suite once on the combined head. Several agents each running the whole suite exhaust the host, and the coordinator's run covers their branches anyway. The deny names the targeted commands the project declares.

**What it matches:** a Bash command that would RUN a declared `full_qa_patterns` entry. The command is split into commands, and each is resolved to the program it starts, through:

- wrappers (`timeout`, `env`, `nohup`, `sudo`, `nice`), including after `--` (`env -- pytest`) and with short flags clustered (`env -iu HOME`, `nice -n5`); `env -` is `env -i`; `timeout` stops reading options at its duration, so `timeout 60 -- x` runs `--`; `env -C DIR cmd` runs `cmd` in DIR, and only `cmd`, and a nested `env -C` moves on from the one before;
- `pushd DIR` and `popd`, followed as a stack alongside `cd`;
- `coproc`, an `alias` under `shopt -s expand_aliases`, and `hash -p PATH NAME`;
- launchers, each with its own flags and operands (`setsid`, `ionice`, `chrt`, `taskset`, `flock`, `xvfb-run`, `time`, `exec -a`, `strace`, `ltrace`, `caffeinate`, `doas`, `ssh-agent cmd`), the ones that run a command after a subcommand (`pyenv exec`, `rbenv exec`, `direnv exec DIR`, `conda run`/`mamba run`/`micromamba run` with `-n`/`-p`; any other subcommand, such as `pyenv which pytest`, runs nothing), the command a `-c` hands to `flock` or `script` (also in a cluster, `script -qc`), and `parallel cmd ::: args`. A shell or Python behind a launcher still reads code piped to it (`cat f | direnv exec . bash`);
- interpreters (`python -m pytest`, `bash -c '...'`), with Python's short flags read letter by letter (`python3 -Ic code`, `-Bm pytest`, `-Wignore`); an interpreter named by a variable is one when its flags say so (`"$PY" -c code`, `"$PY" -m pytest`);
- Python code that CALLS pytest: `pytest.main(...)` under any name it was imported as (`import pytest as p`, `import _pytest.config as c`), `from pytest import main as m` then `m()`, a `"pytest"` process argv, or a command line handed to a process. It is judged as a pytest run whose words are the code's quoted literals, of which only a path-shaped one targets it, plus the words after the code when it reads `sys.argv`. Importing pytest, or printing its version, runs nothing. When the code can start a process at all (it imports or names `subprocess`, `pty`, `asyncio`'s `create_subprocess_*`, or an `os` process function, however spelled), EVERY string literal in it is read as a command, wherever it sits: a variable, a dict, a returned value, a concatenation, an f-string or `.format()` (their constant parts), `" ".join([...])` and a list read as argv. A string whose first word Python computes (`f"{n} files"`) names a program built at run time and is not seen. The code may come from `-c`, a heredoc, a here-string, a pipe or a file;
- grouping, and a function defined with or without the `function` keyword;
- `uv run`/`poetry run`/`pdm run`/`pipx run`/`hatch run env:cmd`, `hatch test` (hatch's pytest), and `coverage run [-m] cmd`;
- `uvx`/`uv tool run`, with any version pin such as `pytest@8`;
- code a shell runs from a string: `eval`, `bash <<< '...'`, and `echo`/`printf` output (formatted as `printf` formats it) piped into a shell (`echo 'pytest' | bash`, `bash < <(echo pytest)`, `bash <(echo pytest)`); `/dev/stdin`, `/dev/fd/0` and `-` as a script are stdin; `bash -c "$(cat f)"` and `eval "$(cat f)"` run the file. A producer that only sets up shell state runs no QA and is not judged unseen, since none of them read a file. The list is exact, program AND subcommand: `ssh-agent` with only `-s` or `-c`, `pyenv`/`rbenv`/`nodenv init`, `direnv export`, `conda shell.<shell> hook`, `brew shellenv`, and `<program> completion <shell>` with `completion` the first word and the shell name the only one after it. So `eval "$(pyenv init -)"` and `source <(kubectl completion bash)` are allowed, while `eval "$(pyenv exec cat f)"`, `eval "$(cat f completion)"` and a producer named by a path (`eval "$(./ssh-agent)"`) are judged like any other producer;
- code in a FILE: a script run by its name or path (`bash run.sh`, `./run.sh`, `source run.sh`, `python3 run.py`, the kind taken from its `#!` line), and a file fed on stdin (`cat commands.txt | bash`, `bash < commands.txt`). It is read and judged with its own arguments (`"$@"`, `$1`, `${1:-default}`), unless it is a program the project declares, which its pattern judges. A file run by its PATH (`./run.sh`) with no execute bit runs nothing, as `execve` refuses it, unless the same command may change modes first (`chmod`, `install`, ...). `~`, `$HOME` and `$PWD` at the start of a path are where they point. Each path is read once per event, from a 16 MiB read budget per event. Each distinct `(path, kind, argv, directory, PYTEST_ADDOPTS)` is PARSED at most once per event, at each depth — a file that feeds itself back, or is referenced many times in one command, reuses the first verdict rather than being re-parsed at every reference;
- a `$(...)` or backtick substitution, including one inside double quotes (`x="$(pytest tests)"`). As the command word, it runs its producer's output: `$(cat f)` runs the file's text as words and as shell code, `$(which pytest)`, `$(command -v pytest)` and `$(type -P pytest)` run the program they print, and an empty producer runs the words after it;
- a variable the command sets (`P=pytest; $P tests`, `export P=...`, `CMD="$CMD --flag"`), `${NAME:-word}` and `${NAME:=word}` as `word` when NAME is not set, and a `for` loop's variable, which takes each listed value;
- `PYTEST_ADDOPTS=...`, set on the command or exported, whose words pytest reads as its own;
- `xargs cmd` and `builtin`.

`py.test` is read as `pytest`, its other name. ANSI-C quoting (`$'...'`) is decoded as bash decodes it, including `\xHH`, octal `\NNN`, `\uHHHH` and `\UHHHHHHHH`, so `llm_qa.py $'all'` is `llm_qa.py all` and `$'py\x74est'` is `pytest`.

**What cannot be seen fails closed.** Each such deny carries a `JUDGED UNSEEN` line saying why:

- a command that cannot be parsed (an unbalanced quote), or chains more than 32 launchers, and names a declared program;
- a command longer than 32 KiB that names a declared program;
- MORE CODE THAN ONE JUDGEMENT PARSES: every parse draws on one budget per call, counted in bytes — the command's own, each nested `bash -c`, each file's text and each Python literal's, re-parses included — of 96 KiB. Code the budget cannot cover is denied (`too-much-code-to-judge`), whatever it holds, and never narrowed or skipped;
- code nested deeper than is followed: a shell's `-c` inside another's more than three levels down, or a script that runs a script more than eight files deep (`code-nested-too-deep`);
- a file too large to parse (a shell file over 32 KiB, a Python file over the 96 KiB budget) is scanned RAW for a declared program's name, comments and strings included, since a scan cannot tell them from a line that runs; any hit denies;
- a program named at run time: a substitution as the command word that is not one of the forms above, judged as each declared program it names, and denied as unread code when it names none but reads a file (`$(awk 1 f)`); a variable the code does not set, judged as each declared program the code holding it names;
- a script path led by a variable the code never sets (`bash "$SCRIPT"`, `cat "$SCRIPT" | bash`): it names a file that cannot be known;
- Python that imports or runs a module by a computed name (`importlib.import_module(name).main()`), or runs a computed string, judged as pytest;
- code a shell or Python reads that cannot be seen: from a producer that is not understood (anything but `echo`, `printf` and `cat FILE`: `cat f g`, `cat < f`, `awk`, `grep`, a `tee` in the chain, a program's output), from another descriptor (`/dev/fd/3`), from a FIFO or a device, from a file this command also writes (`>`, `>>`, `tee`), or from a file past the read budget;
- an OPERAND built at run time: `pytest tests/unit/x.py $(cat more.txt)`, `pytest tests/unit/x.py "$EXTRA"`, an `@file` pytest reads arguments from, and a `--pyargs` package not found in the directory the command runs in;
- a brace expansion past its limits (64 alternatives, 32 groups), when an alternative holds a `/`. Without one, each group is read as `*`, a glob of the same reach, so `tests/unit/qa/test_{a,b}{c,d}...py` stays targeted however many groups it has;
- a run that may be bare: a changed-files listing that may be empty, and the arguments `xargs` reads from stdin.

A listing of changed files is a targeted run only when it cannot leave the run bare: `git diff --name-only main -- tests | xargs -r pytest` (`-r` is `--no-run-if-empty`; plain `xargs` runs the command once on empty input), or `pytest tests/unit/qa/test_x.py $(git diff --name-only main -- tests)`, beside a named path. A `for f in $(git diff --name-only); do pytest "$f"; done` loop is targeted too, as it runs nothing on an empty list. The listing is `git diff --name-only`, optionally filtered through `grep`, `sort` or `uniq`; one steered to print other words is none: `--format`, `--pretty`, `--line-prefix`, `--output`, `--no-index`, the empty tree, a word built at run time, `grep --label`, and `git log`/`git show`, which print commit messages. A word built at run time is itself accepted when it is a substitution whose code is exactly ONE command, `git merge-base <rev>...` with no flag but `--`: that always prints one commit, never the empty tree, so `git diff --name-only "$(git merge-base main HEAD)" -- tests` means the same as `git diff --name-only main...HEAD -- tests`, quoted or not. `-a`, `--fork-point`, `--octopus`, or anything chained after it (`|| echo <empty tree>`, `| git mktree`) is refused.

`find [paths] [tests] -exec cmd {} ;` (or `+`, or `-execdir`/`-ok`/`-okdir`) is followed: `{}` is find's start paths, wherever it appears in a word (`{}/`, `./{}`, `{}/unit/..`), judged as `cmd`'s own operand. A test (`-name`, `-path`, `-type`, ...) can only select a SUBSET of the start paths, and `-exec ... +` runs nothing when nothing matches, so targeted start paths stay targeted — `find tests/unit/qa -name 'test_*.py' -exec pytest {} +` is as targeted as `pytest tests/unit/qa` — and a full one stays full: `find tests -name 'test_*.py' -exec pytest {} +` is denied. The `| xargs` spelling of a find listing is not followed the same way; it is judged as any other unread producer.

A runner flag no table lists may take a value (`uv run --color never pytest`), so the word after it is tried both as that value and as the command.

**Always allowed:** the main thread's own run; a mention in a commit message, `grep`, `echo` or `cat`; a run carrying one of the pattern's `read_only_flags`; and any run that targets a path narrower than the whole suite.

**Options:**

| Option                 | Default | Meaning                                                                                                          |
| ---------------------- | ------- | ---------------------------------------------------------------------------------------------------------------- |
| `full_qa_patterns`     | `[]`    | Entries `{id, command, full_args?, full_words?, bare_is_full?, read_only_flags?, value_flags?, option_grammar?}` |
| `targeted_qa_commands` | `[]`    | Commands the deny lists under "RUN INSTEAD"; empty names the generic form                                        |

In a pattern:

- `command` is the program's basename.
- `full_args` lists the PATHS that make it the whole suite (`tests`, `.`), judged from the repository holding them.
- `full_words` lists the WORDS that make it the whole suite wherever it runs (`llm_qa.py all`): matched literally, never as paths, so a directory named `all` where the command stands changes nothing. Omit both lists and every run is full.
- `bare_is_full` makes a run that targets no path full. Such a run collects the directory it runs in, so it is judged as the operand `.` from there: `cd tests/unit/qa && pytest -q` is targeted.
- `value_flags` lists flags whose value can look like a path (`--rootdir .`, `--range A..B`).
- `option_grammar: pytest` supplies pytest's complete option set, with and without values, for pytest and its common plugins.

Under `option_grammar`, every word no flag claims is an operand, and targets the run unless it names the suite: pytest stops on a path it cannot find, so `cd tests/unit && pytest tests` runs nothing. Without a grammar, only a PATH-LIKE word targets a run. That is a word that:

- contains `/` or `::`;
- ends in `.py`; or
- names something that exists in the directory the command runs in. That is the event's working directory, moved by any `cd` earlier in the same command.

A path operand is normalised (`tests/unit/../unit`, `tests//unit` and `tests/unit/qa/..` are what they name) and resolved from the directory the command runs in (so `cd tests/unit/qa && pytest .` is the `tests/unit/qa` run). It is then judged against the repository that CONTAINS it, the nearest directory holding `.git` or `pyproject.toml`: its root, a `full_args` entry or an ancestor of one is full. So `pytest untracked/worktrees/wt/tests`, run from the main checkout, is that worktree's whole suite. Where no repository is found, the event's working directory stands in for the root, and an operand at or above that directory is always full.

A glob or brace operand is judged by what the shell expands it to, sequences included (`{t..t}ests` is `tests`). `tests/*`, `tests/{unit,integration}` and `tests/unit/**/test_*.py` reach the whole of a full directory. `tests/unit/handlers/test_*.py` names files in one directory and is targeted, so name the directory that holds the files: `tests/unit/qa/test_llm_qa*.py`, not `tests/unit/**/test_llm_qa*.py`. Brackets after `::` select a parametrised test and are no glob.

Without a grammar, any other word is ignored, so a bare flag value such as `--timeout 60` cannot make a full run look targeted. A path-shaped value can: without a grammar, the word after an unlisted flag is still read as a target. With `option_grammar`, a flag the grammar does not know (a plugin's) is read as taking a value, so `--json-report-file out/r.json` does not target the run. To avoid a false deny, name the test paths before such a flag, or write it as `--flag=value`.

A malformed entry is skipped and logged. `hooks-daemon check` reports a handler enabled with no usable pattern.

**Scope must stay `SUB`.** Any other `scope:` override makes the handler deny the coordinator's own full gate, so nobody can run it. `hooks-daemon check` reports that as a misconfiguration.

**Coverage:** proven for Agent-tool sub-agents and in-process teammates, whose payloads carry `agent_id`. A Workflow-tool agent's payload is unmeasured, so the handler is not claimed to see one. It keys only on `agent_id` being present, so no change is needed if Workflow agents turn out to carry it.

**What "full" covers is what the project declares.** A resource guard for cooperating agents, not a security boundary:

- a program the project has not declared is not a full run, and a project runner such as `tox` or `nox` runs whatever the project's config says, which is not read. A script run by its name is read (see above), but judged by its name alone when it cannot be read: with no known directory, or as a binary. Declare each program that runs the whole suite in `full_qa_patterns` (for example `{id: tox, command: tox}`);
- a wrapper or launcher not listed above has its own grammar, so an unknown one is judged as the program it names. Add it to the handler's tables when one is found;
- a `cd` target the shell would expand (`cd $DIR`) leads somewhere unseen. After one, a path is judged by its shape and its words. Every `cd` is followed in order, including one inside a subshell or after `||`.

**What is not seen** is a program whose NAME is built at run time from pieces: `P=$(printf 'py%s' test); $P tests`, a Python string whose first word is computed (`f"{tool} tests"`), or `subprocess.call(["py" + "test"])` in Python. No parser can know what such a name will be without running the code that builds it. Nor is a script whose PATH the code builds at run time — from a substitution (`"$(dirname "$0")/run.sh"`) or from a variable it assigns — since where that path leads cannot be known without running the code.

The false denies the fail-closed rules accept: an operand built at run time (`$(cat more.txt)`, `"$EXTRA"`), arguments `xargs` reads from stdin (`echo tests | xargs pytest`, `find ... | xargs pytest`), code fed through a producer that is not understood (a script that pipes a downloaded installer into `sh`), a command over 32 KiB, or a file too large to parse, that mentions a declared program even in a comment, and a command whose code passes the parse budget. Spell the paths out literally, or run each script in its own Bash call, instead.

The coordinator's full gate still runs before the main branch moves.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    subagent_full_qa_blocker:
      enabled: true
      priority: 32
      options:
        full_qa_patterns:
          - id: pytest-whole-suite
            command: pytest
            full_args: [tests, .]
            bare_is_full: true
            option_grammar: pytest
            read_only_flags: [--collect-only]
        targeted_qa_commands:
          - "pytest <explicit test files or directories>"
```

---

#### verification_result_gate

| Property       | Value                      |
| -------------- | -------------------------- |
| **Config key** | `verification_result_gate` |
| **Priority**   | 34                         |
| **Type**       | Blocking (ships advisory)  |
| **Event**      | PreToolUse                 |

**Description:** Flags a **verifier** (`ansible-lint`, `shellcheck`, `pytest`,
`ruff`, `mypy`, `yamllint`, `go vet`, `bash -n`, `php -l`, `golangci-lint`,
`npm test`, `ansible-playbook --syntax-check`, …) followed by a **mutator**
(`git add`/`commit`/`push`/`tag`, `gh pr create`/`gh issue create`/`gh pr merge`, a real `ansible-playbook` run) in the SAME Bash invocation with
nothing consuming the verifier's exit status. A NEWLINE separates commands
exactly as `;` does — the motivating incident put the lint on one line and the
commit on the next, so the lint failed and the commit ran anyway.

Any of these stands the handler down: `verifier && mutator`; `verifier || { …; exit 1; }`; `rc=$?` followed by an `if`/`case` on it; the statements
run in a fresh process whose own script sets errexit (`bash -c 'set -euo pipefail; …'`, or `bash <<'EOF'` with the `set` inside the body). A top-level
`set -euo pipefail` does NOT stand it down: under the current Claude Code Bash tool the command runs inside an `&&` list, where bash ignores errexit.
Printing `$?` is NOT consuming it.
`ansible-playbook` appears on both tables and is classified by its flags —
`--syntax-check`/`--check` make it a verifier, their absence a mutator.

This is not a style rule about `;` versus `&&`: statements with no mutator
(no-match `grep -q`, labelled diagnostic sweeps, `echo "exit=$?"` observers)
never fire.

**Options:**

| Option            | Type        | Default | Description                                                                    |
| ----------------- | ----------- | ------- | ------------------------------------------------------------------------------ |
| `mode`            | `str`       | `warn`  | `warn` injects advisory context naming the pair; `block` denies the tool call. |
| `extra_verifiers` | `list[str]` | `[]`    | Additive literal command names treated as verifiers (never regexes).           |
| `extra_mutators`  | `list[str]` | `[]`    | Additive literal command names treated as mutators. Tables cannot be replaced. |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    verification_result_gate:
      enabled: true
      priority: 34
      options:
        mode: warn
        extra_verifiers:
          - "my-project-check"
        extra_mutators:
          - "terraform apply"
```

---

#### bash_safe_mode

| Property       | Value                                |
| -------------- | ------------------------------------ |
| **Config key** | `bash_safe_mode`                     |
| **Priority**   | 36                                   |
| **Type**       | Blocking (ships disabled + advisory) |
| **Event**      | PreToolUse                           |

**Description:** Opt-in bash safe-mode forcer (Plan 00270) — the counterpart
Plan 00268 deferred. When enabled, a Bash invocation with multiple sequenced
statements (`;` or newline separated) must declare the required `set` safety
flags — by default `set -e` (errexit) and `set -o pipefail` (`set -euo pipefail` satisfies both). A command already carrying a satisfying prelude, a
single statement, and a pure `&&` chain (which splits to one statement) are
never flagged, and neither is a command that runs its body in a fresh `bash -c 'set -euo pipefail; …'`. The message and resident guidance lead
with the forms that actually stop on a failing step (`&&`, `|| exit 1`, a `bash -c` wrapper) and teach `set -e`'s blind spots
(disabled inside `if`/`while` conditions and under `!`; non-final `&&`/`||`
operands; `local x=$(fail)` masking; SIGPIPE under `pipefail`; and, under the
current Claude Code Bash tool, a top-level `set -e` not stopping the command at
all because the tool runs it inside an `&&` list) so the prelude is never
mistaken for a guarantee. The prelude is still accepted, and `pipefail`/`-u`
still work. Its sibling `verification_result_gate` does not treat a top-level
`set -e` as consuming a verifier's result, for the same reason.

`mode: inject` (auto-prepending the prelude via PreToolUse `updatedInput`) is
reserved but NOT implemented: the daemon's PreToolUse response schema does not
model the field. The value is rejected at config load with a message naming
that gap.

**Escape hatch** for commands that must run every statement (diagnostic
sweeps, exit-code observers): `MUST_SKIP_SAFE_MODE_BECAUSE="explain why"; <command>`.

**Options:**

| Option              | Type        | Default                   | Description                                                                    |
| ------------------- | ----------- | ------------------------- | ------------------------------------------------------------------------------ |
| `mode`              | `str`       | `warn`                    | `warn` injects advisory context; `block` denies. `inject` is rejected at load. |
| `require`           | `list[str]` | `["errexit", "pipefail"]` | Flags to demand: `errexit`, `pipefail`, `nounset`. `nounset` is off-default.   |
| `min_statements`    | `int`       | `2`                       | Sequenced-statement threshold; single statements are never flagged.            |
| `only_with_mutator` | `bool`      | `true`                    | Scope to commands containing an entry from the shared mutator table.           |
| `exempt_patterns`   | `list[str]` | `[]`                      | Additive regexes matched against the whole command.                            |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    bash_safe_mode:
      enabled: true          # ships OFF; enabling is a per-project policy act
      priority: 36
      options:
        mode: warn
        require: [errexit, pipefail]
        min_statements: 2
        only_with_mutator: true
```

---

#### security_antipattern

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `security_antipattern` |
| **Priority**   | 14                     |
| **Type**       | Blocking               |
| **Event**      | PreToolUse             |

**Description:** Blocks Write/Edit of files containing OWASP-class security antipatterns, across every supported language. Fix the code to use the safe pattern instead.

**Blocked categories:**

- **Code injection** -- `eval`, `exec`, `new Function`, `__import__`, `instance_eval`, `yaml.load`
- **Command injection** -- `os.system`, `subprocess(..., shell=True)`, `shell_exec`, `proc_open`, `Runtime.exec`, `Process.Start`, `IO.popen`
- **Unsafe deserialization** -- `pickle.load`, `Marshal.load`, `unserialize`, `ObjectInputStream`, `XMLDecoder`, `BinaryFormatter`
- **XSS** -- `innerHTML`, `dangerouslySetInnerHTML`, `document.write`, `template.HTML`/`JS`/`URL`
- **Hardcoded credentials** -- AWS access keys, GitHub tokens, Stripe keys, private key blocks

**What it does NOT detect:** this is pattern matching on known-dangerous
constructs, not analysis. **SQL injection, weak hashing and path traversal are
not detected** in any language -- each is a property of how a value *flows*,
which a regex cannot see (a concatenated query is only a vulnerability if the
concatenated part is attacker-controlled). Do not read a passing write as
"this code is secure". Coverage also varies by language: a construct blocked
in one is not necessarily blocked in another. See Plan 00204.

**Options:**

| Option          | Type        | Default | Description                                                                                            |
| --------------- | ----------- | ------- | ------------------------------------------------------------------------------------------------------ |
| `exclude_paths` | `list[str]` | `[]`    | Gitignore-style globs exempting files from scanning. Unioned with `daemon.exclude_paths` and defaults. |

**Built-in exclusions:** `vendor/`, `node_modules/`, `tests/fixtures/`, `tests/assets/`, docs and rule-definition directories.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    security_antipattern:
      enabled: true
      priority: 14
      options:
        exclude_paths:
          - "samples/insecure/**"
```

---

#### sensitive_content

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `sensitive_content` |
| **Priority**   | 14                  |
| **Type**       | Blocking            |
| **Event**      | PreToolUse          |

**Description:** Blocks a Write/Edit whose ADDED text matches a configured
sensitive pattern or a term in a gitignored secret word list. Only added text
is checked — on `Edit` that is `new_string` — so removing sensitive content is
never blocked.

Two sources, with **deliberately different disclosure rules**:

- **Public patterns** (`public_patterns`) — named regexes. The deny reason
  names the pattern and where it matched (file path and line, the git field, or
  the `gh` body) but never the matched text, so the value does not reach the
  transcript.
- **Secret word list** (`secret_word_list_path`) — a gitignored file of terms
  that must never be echoed. A matched term appears nowhere: not in the deny
  reason, not in any log, not in payload capture, not in an archived
  transcript. The deny reason names only a position (`entry N of M in the secret word list`), which is meaningless without the gitignored file. Ask
  the operator what the entry covers — do not try to guess what matched, and do
  not open the file: it is itself read-protected by
  [`secret_file_guard`](#secret_file_guard) (Plan 00272).

A missing, empty or comments-only secret file makes that source inert by
design, so a checkout without the file still works. When the config names the
list and it is missing, [`secret_file_hygiene_checker`](#secret_file_hygiene_checker)
says so once at SessionStart.

**Four surfaces, one guard.** The same two sources judge everything a tool call
would introduce:

- `Write`/`Edit` — the file's path and its added text.
- `git` metadata commands — the command line of `git commit` (message),
  `git tag`, `git branch` / `checkout -b` / `switch -c`, `git config user.*`
  and `git merge -m`. Reads (`git log --grep`, `git tag -l`, `grep`) are never
  candidates.
- `git commit` staged content — the ADDED lines of every file the commit would
  record (the working tree for `git commit -a`), because a file that arrived
  by `mv`/`cp` or a shell redirect never passed a `Write`/`Edit`. The deny
  names only the file path and the pattern name or entry index, never a line.
  Removing a term is never blocked, binary blobs are skipped, and a file whose
  added lines exceed 512 KiB (or a commit past 4 MiB in total) is stood down
  with a log line rather than scanned partially. `git push` is not a surface:
  it carries nothing a commit did not.
- `gh` bodies — `gh issue|pr comment|create|edit` with an inline `--body`/`-b`
  or a `--body-file`/`-F <file>` (read at check time; named by path only). A
  GitHub comment is more public than a commit and cannot be retracted by a
  history rewrite. `gh api` and a body piped on stdin are not covered.

**Faithful vendored copies.** Public patterns do not judge the body of a
remote-docs capture whose body still matches its recorded `source_sha256`:
upstream's bytes cannot carry your material. A copy edited after capture is
scanned normally, and the secret word list always applies. The same rule
governs `Write`, `git commit` and the whole-tree QA check; see
[CLAUDE/RemoteDocs.md](../../CLAUDE/RemoteDocs.md#sensitive-content-and-vendored-copies).

**Options:**

| Option                  | Type         | Default                      | Description                                                                                                                 |
| ----------------------- | ------------ | ---------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `public_patterns`       | `list[dict]` | `[]`                         | Named regexes: `{name, pattern, description}`. Safe to name, so matches are reported in full.                               |
| `secret_word_list_path` | `str`        | `.claude/block-words.secret` | Path to the gitignored term list, one per line; `#` comments ignored. Matches are reported by index only, never by content. |
| `exclude_paths`         | `list[str]`  | `[]`                         | Gitignore-style globs exempting files from scanning. Unioned with `daemon.exclude_paths` and the built-in defaults.         |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    sensitive_content:
      enabled: true
      priority: 14
      options:
        public_patterns:
          - name: internal-host-prefix
            pattern: "internal\\.example\\.corp"
            description: "Internal hostname convention — do not commit"
        secret_word_list_path: ".claude/block-words.secret"
```

Add the secret list to `.gitignore` (`*.secret` covers it) so the terms it
protects are never committed alongside the rule that blocks them.

---

#### issue_filing_gate

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `issue_filing_gate` |
| **Priority**   | 14                  |
| **Type**       | Blocking            |
| **Event**      | PreToolUse          |

**Description:** Denies `gh issue create` against the hooks-daemon repository
unless `--body-file`/`-F` names a document `hooks-daemon issue-report` produced
and nobody has edited since. That tracker is public and an issue cannot be
retracted, so a pasted config, log excerpt or absolute path costs the client
permanently — while an over-redacted report costs one round trip.

**What it does NOT touch**, because a gate that blocks ordinary work gets
switched off:

| Left alone                            | Why                                                                                                |
| ------------------------------------- | -------------------------------------------------------------------------------------------------- |
| Issues on your own repository         | Nothing to do with this daemon. The target comes from `--repo`/`-R`, never a mention.              |
| `gh issue comment`, `list` and `view` | No generator produces a comment body; `sensitive_content` scans one for secret terms.              |
| The daemon's own repository           | It stands down in self-install, so the project's own issue workflow is unaffected.                 |
| `--web`                               | It files nothing — it opens GitHub's forms, which state the rule; the defect form needs two ticks. |

With no `--repo` and no `GH_REPO`, the target is read from the working directory's git remotes, as `gh` itself does. ANY remote pointing at this repository counts, not only `origin`: `gh` chooses from the whole set and prefers one named `upstream`. A fork filing on its own tracker passes `--repo`, which always wins.

`--web` is the deliberate hole, and it is what keeps the gate honest. Someone
who genuinely cannot run the generator — a defect that stops the CLI, a machine
without the install — still has a route that puts a human in front of the rule.
A gate whose only escape is evasion teaches evasion.

**The remedy is one command.** `hooks-daemon issue-report --fields <file.json>`
collects a controlled field set and gathers no hostname, no config dump, no
environment file and no logs — they are never collected rather than scrubbed
out afterwards. File the document it writes.

Editing that document is refused: the digest in its provenance header stops
matching. That is the failure this catches — a clean report edited to paste in
"just the relevant bit of the log", then filed. Extra detail belongs in the
reproduction field, where the checks still run over it. The header is tamper
EVIDENCE, not authentication: it catches the accident, not an adversary.

The gate proves the body is the one the generator built. It does not prove the
prose you wrote inside it is safe to publish — read the report before filing.

No options. The full SOP is in [BUG_REPORTING.md](../../BUG_REPORTING.md).

**Config example:**

```yaml
handlers:
  pre_tool_use:
    issue_filing_gate:
      enabled: true
      priority: 14
```

---

#### secret_file_guard

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `secret_file_guard` |
| **Priority**   | 14                  |
| **Type**       | Blocking (terminal) |
| **Event**      | PreToolUse          |

**Description:** Denies any tool call that would put a protected file's
CONTENTS into context (Plan 00272). `Read`, `Write`, `Edit`, `NotebookEdit`
and `Grep` on a protected path are denied (Grep is a content oracle in every
output mode), and so is ANY `Bash` command whose text mentions one — `cat`,
`head`, interpreter one-liners, `cp`/`mv` relocation, command substitution,
sourcing. **Deny-by-default, not a list of bad readers** (the `sed_blocker`
framing); there is no echo exemption and no commit-message exemption.
Authoring a SCRIPT that references a protected path is denied too (the
write-then-execute route); markdown/prose naming a protected file stays
writable. A `Write` or `Edit` whose scan the guard cannot finish (for example
a `cd "$R"` whose words it cannot follow while the link scan is unfinished) is
allowed with a warning that says what was not checked, like any other call the
guard cannot judge (below); a literal protected path in the same content is
still denied. `Glob` is never blocked — presence is the feature.

**Code Mode:** a REPL script's own file API reads with no `Read` event, so the
guard judges the script text (`PreToolUse:REPL`) before it runs. A protected
path written literally in the script (string escapes decoded) is denied under
R-SECRET-READ. A path computed at run time (variables, function results) is
not judged. The script's `$` and `tools.*` calls are left to their own
PreToolUse, so `secret-meta` works from a script as it does in Bash. With Code
Mode requested, `secret_file_hygiene_checker` says so at every new session.

Two sanctioned routes remain: the `hooks-daemon secret-meta <path>` CLI
(existence, bucketed size, mtime, permissions with a `chmod 600` hygiene
hint, and a keyed HMAC digest — never content), and allowlisted consumers
with the path in flag position (`ansible-playbook --vault-password-file …`;
`ansible-vault view|decrypt` stay denied — those subcommands print secrets).

**A file encrypted at rest is not protected** (Plan 00459). The globs pick
by name, so an encrypted vars file such as `group_vars/all/vault_passwords.yml`
matches `*vault_pass*`. When a protected file's content is a whole-file
Ansible Vault payload, checked on every call with no cache, it can be read,
grepped and edited, and named in ONE plain Bash command: `git add|commit|status|mv|rm`, `cat`, `ls`, `cp`, `mv` and a few others. The
command can have no `&&`/`;`/`|`, no `$`/glob/`~`, and every protected path
in it must be encrypted. Commands that could decrypt it (`ansible*`, `git diff|log|show`) stay denied, and so does authoring a script that names it.
Decrypted in place, the file is fully protected again. YAML with only
inline `!vault` values and SOPS files stay protected. The full rules are in
the handler's guidance (`bin/hooks-daemon explain-handler secret_file_guard`).

**A new script is read when it runs.** A command that runs a shell script
(`bash f`, `source f`, `./f`) which git does not track, of at most 64 KiB, brings
a warning when the script's text names a protected path. It is never denied for
that. A tracked script is not read, and one that could not be judged says nothing.

**No agent escape hatch** (same doctrine as `artifact_publish_blocker`): a
human edits this config block to lift protection. Honest limits: this is
defence in depth over an OS boundary the project must set independently.
**The guard denies only on a positive finding** (Plan 00483): a literal
protected path or name in the command, or a protected file that a recursive
read provably reaches. A `Grep` rooted at a directory, a Bash recursive search
(`grep -r`, `rg`, `git grep`) and a glob are judged against a cached index of
the protected files that exist, built from `git ls-files` at session start and
refreshed in the background, so the size of the tree costs nothing; `rg` and
`ag` are judged on the files git does not ignore. A call the guard cannot judge
(a command it cannot read, a cap or the scan deadline, an unresolved variable,
an internal error, no index yet) is ALLOWED with an advisory that says what was
not checked. NOT covered at all: string-assembled paths, cross-invocation
shell state, pre-existing hard links or copies made before the guard was
enabled, pre-existing scripts that open the file internally, and a
look-alike consumer created in-session (the allowlist matches the command
BASENAME, so a local wrapper named `ansible` passes as the real one).
`*.secret*` is intentionally broad: any Bash token containing `.secret`
trips it — including repo-wide greps for that string; ask the user or have
a human narrow the config when that bites.

**Options:**

| Option              | Type         | Default        | Description                                                                                                                                                                                                                                                        |
| ------------------- | ------------ | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `protected_paths`   | `list[str]`  | `[]`           | Gitignore-style globs, combined with the defaults per `mode`.                                                                                                                                                                                                      |
| `mode`              | `str`        | `additive`     | `additive` merges `protected_paths` onto the defaults (`*.secret*`, `.vault-pass*`, `*.vault-password`, `*vault_pass*`, `id_rsa`, `id_ed25519`); `replace` uses only the project list. An unknown mode behaves as `additive` (fail closed toward more protection). |
| `allowed_consumers` | `list[dict]` | Ansible family | Additive entries: `{command, path_flags, denied_subcommands}`.                                                                                                                                                                                                     |
| `allow_plain_hash`  | `bool`       | `false`        | When true, `secret-meta` also reports exact `size_bytes` and plain `sha256`. Honoured only from the config of the project that contains the file; a `--project-root` elsewhere never grants it.                                                                    |
| `exclude_paths`     | `list[str]`  | `[]`           | Scopes ONLY the authored-script content scan (a protected path itself is never excludable). Unioned with `daemon.exclude_paths`.                                                                                                                                   |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    secret_file_guard:
      enabled: true
      priority: 14
      options:
        mode: additive
        protected_paths:
          - "secrets/prod-token"
        allowed_consumers:
          - command: "my-deploy-tool"
            path_flags: ["--secret-file"]
```

---

#### flaggable_content_channel_guard

| Property       | Value                             |
| -------------- | --------------------------------- |
| **Config key** | `flaggable_content_channel_guard` |
| **Priority**   | 14                                |
| **Type**       | Blocking (terminal)               |
| **Event**      | PreToolUse                        |

**Description:** Ships DISABLED (opt-in; Plan 00278 Phase 3d.1). Closes the
one contamination channel [`flaggable_work_advisor`](#flaggable_work_advisor)
can only advise about: content-revealing git commands (`git diff`,
`git show`, `git log -p`/`--patch`, `git add -p`/`--patch`) and the
`grep`/`rg`/`egrep`/`fgrep` family pull a flaggable file's content into
context inside a routine command's output, with no deliberate `Read` at all.

A recursive search whose roots or exclusions cannot be placed (a shell expansion, unparseable quoting, `git --git-dir`/`--work-tree`, unknown pathspec magic, a relative root with no working directory) is allowed with an advisory; a literal `git -C <dir>` is placed as `cd <dir>` would be; a root that positively reaches the flagged directory still denies the whole command.

Denies a Bash command segment (statements and pipe/`&&`/`||` spans, quote-
and heredoc-aware) whose SHAPE is content-revealing AND that references a
path matching `flaggable_path_globs`. A plain `git status`, `git log` (no
`-p`), or `git add <path>` (no `-p`) is NOT content-revealing and stays
allowed even when it names a flaggable path — this is a command-SHAPE guard,
not a blanket ban on mentioning a flaggable path in Bash.

**No agent escape hatch** (same doctrine as `secret_file_guard`): an agent
that could type its own justification would have self-authorised exactly the
disclosure this guard exists to prevent. Only a human may lift it, by
editing config.

**Options:**

| Option                             | Type        | Default    | Description                                                                                                               |
| ---------------------------------- | ----------- | ---------- | ------------------------------------------------------------------------------------------------------------------------- |
| `flaggable_path_globs`             | `list[str]` | `[]`       | Gitignore-style globs. Inert until configured — the flaggable boundary is project-specific.                               |
| `extra_content_revealing_patterns` | `list[str]` | `[]`       | Raw regexes matched against a command segment. ALWAYS additive — there is no way to discard the built-in git/grep shapes. |
| `mode`                             | `str`       | `additive` | Governs only `flaggable_path_globs`: `additive` merges onto the (empty) seed; `replace` uses only the project list.       |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    flaggable_content_channel_guard:
      enabled: true
      priority: 14
      options:
        flaggable_path_globs:
          - "firewall/**"
        extra_content_revealing_patterns:
          - '^git\s+blame\b'
```

---

#### quarantine_artefact_read_guard

| Property       | Value                            |
| -------------- | -------------------------------- |
| **Config key** | `quarantine_artefact_read_guard` |
| **Priority**   | 14                               |
| **Type**       | Blocking (terminal)              |
| **Event**      | PreToolUse                       |

**Description:** Ships DISABLED but PRE-SEEDED (opt-in; Plan 00278 Phase
3d.2) — unlike `flaggable_work_advisor`'s empty seed, the marker convention
is project-independent, so enabling this handler needs no configuration.

Enforces the two-file artefact contract's read boundary by PATTERN, not
trust: a subagent reports back through a mandatory
`<topic>-opus-security-SUMMARY` (always safe to read) and an optional
`<topic>-opus-security-DETAIL` holding the raw flaggable substance, which the
coordinator must NEVER read. Denies `Read`/`Edit`/`Grep`/`NotebookEdit` on a
path matching `quarantine_artefact_globs` (default seed:
`*-opus-security-DETAIL*`), and any Bash command whose SHAPE reveals file
content (`cat`, `head`, `tail`, `less`, `more`,
`grep`/`egrep`/`fgrep`/`rg`, `strings`, `xxd`/`hexdump`/`od`, `awk`, or an
interpreter one-liner) mentioning such a path. A `Grep` rooted at a
DIRECTORY gets the same bounded protected-name walk as `secret_file_guard`.

**Code Mode:** the REPL's file API reads with no `Read` event, so a REPL
script (`PreToolUse:REPL`) whose read call (`file(...)`, `readFileSync(...)`)
names such a path literally is denied in any context, while `write()`/`edit()`
stay allowed for the quarantine subagent. A main-thread script naming one
literally anywhere is denied too. A path computed at run time (variables,
function results) is not judged. A read call is recognised only when its
literal path directly follows the opening parenthesis (whitespace and comments
between them are fine); an extra pair of parentheses around the literal
(`file(('…'))`) is not read as a read call, so in a subagent that form is not
judged.

Writing/creating the artefact is deliberately ALLOWED — the subagent authors
it — so `Write` is never checked, and a Bash command that AUTHORS the path
(`cat > file <<EOF` with a redirect) is not treated as a reveal. The
subagent also owns the entire git cycle for its own artefacts, so
`git add`/`git commit`/`git push` mentioning the path are unaffected —
content-revealing git commands are `flaggable_content_channel_guard`'s job,
configured against its own path list.

**No agent escape hatch** (same doctrine as `secret_file_guard`). Only a
human may lift it, by editing config.

**Options:**

| Option                      | Type        | Default                                                    | Description                                                                                        |
| --------------------------- | ----------- | ---------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `quarantine_artefact_globs` | `list[str]` | `["*-opus-security-DETAIL*", "*-opus-security-DETAIL.md"]` | Gitignore-style globs, combined with the seed per `mode`.                                          |
| `mode`                      | `str`       | `additive`                                                 | `additive` merges `quarantine_artefact_globs` onto the seed; `replace` uses only the project list. |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    quarantine_artefact_read_guard:
      enabled: true
      priority: 14
      options:
        quarantine_artefact_globs:
          - "*-project-quarantine-RAW*"
```

---

#### error_hiding_blocker

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `error_hiding_blocker` |
| **Priority**   | 13                     |
| **Type**       | Blocking               |
| **Event**      | PreToolUse             |

**Description:** Blocks code written via Write/Edit that silently swallows errors. Silent suppression masks bugs and makes debugging impossible — handle errors explicitly: log them, return them, or propagate them.

**Blocked patterns (examples):**

- **Python** -- bare `except` clauses with an empty body; catching and discarding all exceptions
- **Shell** -- redirecting stderr to `/dev/null` to silence a failure; `|| true` to suppress a non-zero exit
- **JavaScript/TypeScript** -- empty `catch` blocks
- **Go** -- `_ = err` (discarding an error return without handling it)

**Options:**

| Option          | Type        | Default | Description                                                                                            |
| --------------- | ----------- | ------- | ------------------------------------------------------------------------------------------------------ |
| `exclude_paths` | `list[str]` | `[]`    | Gitignore-style globs exempting files from scanning. Unioned with `daemon.exclude_paths` and defaults. |

**Built-in exclusions:** the canonical vendored/build-directory core (`node_modules`, `vendor`, `third_party`, `dist`, `build`, `.build`, `target`, `.next`, `.venv`, `venv`, `coverage`) plus `tests/fixtures/`, `tests/assets/`, `__fixtures__/`. Use `exclude_paths` for fixtures of deliberately-broken code instead of disabling the handler.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    error_hiding_blocker:
      enabled: true
      priority: 13
      options:
        exclude_paths:
          - "generated/**"
```

---

#### tdd_enforcement

| Property       | Value             |
| -------------- | ----------------- |
| **Config key** | `tdd_enforcement` |
| **Priority**   | 15                |
| **Type**       | Blocking          |
| **Event**      | PreToolUse        |

**Description:** Enforces test-driven development by blocking creation of a production source file until a corresponding test file exists. Write the test first (RED), then the source (GREEN), then refactor.

**This handler is NOT Python-only.** It delegates to per-language strategies (Strategy Pattern) and currently covers **11 languages**: Python, Go, JavaScript/TypeScript, PHP, Rust, Java, C#, Kotlin, Ruby, Swift and Dart. Each strategy knows its own test-file conventions.

**Test file locations checked** (any one satisfies the block):

- Separate mirror tree -- `tests/unit/{subdir}/test_{module}.py`
- Collocated -- `{source_dir}/{module}.test.ts` (JS/TS projects)
- Test subdirectory -- `{source_dir}/__tests__/{module}.test.ts`
- Every declared root -- each `test_path_map` entry, and each NESTED `layout.test_dirs` entry (`tests/Small`, `tests/Large`) as `{entry}/{mirror after src/}/{TestName}`; a bare name such as `e2e` only classifies

**Allowed through without blocking:** vendor directories, `node_modules`, build outputs, generated files, and any extension with no registered strategy.

**The deny message lists every location it searched.** If a project's real test directory is absent from that list, the gate can never be satisfied by moving the test — the directory has to be declared with `test_path_map` below.

**Example trigger:**

```
Write tool creating src/handlers/pre_tool_use/new_handler.py
(when tests/unit/handlers/pre_tool_use/test_new_handler.py does not exist)
```

**Options:**

| Option           | Type         | Default        | Description                                                                                                                                                                                                                                                                                                                                                                    |
| ---------------- | ------------ | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `languages`      | `list[str]`  | all registered | Restrict TDD enforcement to specific languages. Unset or empty enforces EVERY registered language. Takes precedence over the project-wide `daemon.languages` list when both are set.                                                                                                                                                                                           |
| `test_locations` | `list[str]`  | all three      | Which INFERENCE styles to try: `separate`, `collocated`, `test_subdir`. Does not affect `test_path_map`, which is a declaration rather than a style.                                                                                                                                                                                                                           |
| `test_path_map`  | `list[dict]` | `[]`           | Declared `{source_glob, test_dir, mirror?}` mappings for layouts no resolver can infer. `test_dir` is project-root-relative (absolute is rejected). FLAT by default — the test filename goes directly in it. `mirror: true` reproduces the source's directory path after the glob's literal root (`src` for `src/**`) under it: `src/A/Foo.php` -> `{test_dir}/A/FooTest.php`. |
| `exclude_paths`  | `list[str]`  | `[]`           | Gitignore-style globs exempted from TDD enforcement entirely. Additive with the project-wide `daemon.exclude_paths`; neither overrides the other.                                                                                                                                                                                                                              |

**Declaring a test root vs. excluding a path.** Both escape a false block, but they are not equivalent — `exclude_paths` turns the gate OFF for those files, while `test_path_map` keeps it ON and only tells it where to look. Prefer the map. Reach for the exclusion when the files genuinely are not TDD-able, not when their tests merely live somewhere unusual.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    tdd_enforcement:
      enabled: true
      priority: 15
      options:
        languages: ["python", "typescript"]  # omit to enforce all 11
        # A monorepo whose custom PHPStan rules are tested in a flat PSR-4
        # namespace with no src/ segment anywhere in the path. One entry per
        # app: test_dir is project-root-relative, so it is explicit rather
        # than inferred from the source path.
        test_path_map:
          - source_glob: "**/qaConfig/PHPStan/Rules/**"
            test_dir: "apps/app/qaConfig/Tests"
          # A PHP size-suite layout: src/PackageType/OptimiseProbe.php is
          # tested at tests/Small/PackageType/OptimiseProbeTest.php or
          # tests/Large/... — both roots are searched and both are listed
          # in a deny. (Declaring the same two directories in
          # layout.test_dirs achieves this with no test_path_map entry.)
          - source_glob: "src/**"
            test_dir: "tests/Small"
            mirror: true
          - source_glob: "src/**"
            test_dir: "tests/Large"
            mirror: true
        exclude_paths:
          - "**/generated/**"
```

A malformed `test_path_map` entry (not a mapping, missing either key, or a `mirror` that is not a boolean) is logged and skipped rather than raised — one bad line must not disable TDD enforcement wholesale. The skip is visible where you are already looking: the declared directory is simply absent from the deny message's searched-locations list.

---

### Workflow Handlers (Priority 30-55)

Workflow handlers enforce development practices, provide guidance, and manage project structure.

#### plan_number_helper

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `plan_number_helper` |
| **Priority**   | 30                   |
| **Type**       | Blocking             |
| **Event**      | PreToolUse           |

**Description:** Detects bash commands that attempt to discover plan numbers (e.g., `ls -d CLAUDE/Plan/0*`) and blocks them, injecting the correct next plan number instead. Prevents broken bash glob patterns from returning incorrect plan numbers.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    plan_number_helper:
      enabled: true
      priority: 30
      options:
        track_plans_in_project: "CLAUDE/Plan"
```

---

#### plan_journal_guard

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `plan_journal_guard` |
| **Priority**   | 31                   |
| **Type**       | Blocking             |
| **Event**      | PreToolUse           |

**Description:** Denies a plan journal entry written by hand, in any checkout including git worktrees: an `Edit`/`Write` that creates a `JOURNAL/` entry file or changes any existing journal file (entry file or legacy day-file), or a Bash command that does so by any route. Only removing conflict markers, or restoring the committed bytes, is allowed. The deny prints the exact `mkplan.bash --journal <plan> <category> <body-file>` command for that plan, with absolute paths, because the tool stamps the real UTC time and a hand-typed one can be wrong. `mkplan.bash`, `git`, reads and edits that add no line are allowed. Active only when the plan workflow and journalling are on, the journal directory keeps its default `JOURNAL` name, and the checkout's plan directory holds `_JOURNAL_TEMPLATE_.md` and a `mkplan.bash` that offers `--journal`; otherwise it is inert and logs why once. A Bash write whose destination is built at run time, or text the write analysis could not read, is allowed with an advisory because the guard cannot tell where it lands; a literal day-file or `JOURNAL/` target in the same command still denies. Full rule: [CLAUDE/PlanJournalling.md](../../CLAUDE/PlanJournalling.md#appending-an-entry).

**Config example:**

```yaml
handlers:
  pre_tool_use:
    plan_journal_guard:
      enabled: true
      priority: 31
```

---

#### plan_status_snapshot

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `plan_status_snapshot`  |
| **Priority**   | 30                      |
| **Type**       | Advisory (never blocks) |
| **Event**      | PreToolUse              |

**Description:** Sensor for `goal_injection` (PostToolUse): immediately before a `PLAN.md` Write/Edit under the active plan directory, records the plan's current status plus the SHA-256 hash of the PREDICTED post-write text (applying the same edit forward), keyed by `tool_use_id`. `goal_injection` consumes it as ground truth in place of inferring the pre-write status from `old_string`/`new_string` or git HEAD — removing collisions a bare status value could have with a table cell or a plan title, and HEAD's own lag behind an uncommitted flip. Never blocks, never surfaces advisory text. Gated on `goal_injection`'s own resolved config state, so a matching write's read/parse/hash only runs when `goal_injection` is actually enabled.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    plan_status_snapshot:
      enabled: true
      priority: 30
```

---

#### lsp_enforcement

| Property       | Value             |
| -------------- | ----------------- |
| **Config key** | `lsp_enforcement` |
| **Priority**   | 38                |
| **Type**       | Blocking          |
| **Event**      | PreToolUse        |

**Description:** Redirects `Grep` (and Bash `grep`/`rg`) *symbol* lookups to the LSP tools, which are faster and semantically accurate — a text search for a class name matches comments, strings and unrelated files; `goToDefinition` does not.

**Prefer LSP for:**

| Intent                                | LSP operation     |
| ------------------------------------- | ----------------- |
| Where is this class/function defined? | `goToDefinition`  |
| Where is this symbol used?            | `findReferences`  |
| What is this symbol's type/docs?      | `hover`           |
| What symbols does this file define?   | `documentSymbol`  |
| Find a symbol across the project      | `workspaceSymbol` |

**Grep is still correct for:** text patterns in content, log searching, and finding strings in config files. Those are never blocked.

**When LSP counts as available:** only where an enabled Claude Code plugin provides a language server for the searched file type. Claude Code keeps the LSP tool inactive until you install a code intelligence plugin for the language. The file type comes from the Grep `glob`, `type` or `path`, or from a grep/rg command's `--include`, `-g`/`--glob`, `-t`/`--type` and file arguments. A search that names no file type counts as covered by any enabled language server. `ENABLE_LSP_TOOL` is not consulted.

**Options:**

| Option        | Values                             | Default      | Description                                                                                                                                                               |
| ------------- | ---------------------------------- | ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `mode`        | `block_once`, `advisory`, `strict` | `block_once` | `block_once` denies the first symbol-lookup grep per session with guidance and allows retries; `strict` denies every one; `advisory` never denies.                        |
| `no_lsp_mode` | `advisory`, `block`, `disable`     | `advisory`   | Behaviour when no enabled plugin serves the searched file type. `advisory` allows and suggests a code intelligence plugin; `block` denies anyway; `disable` stays silent. |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    lsp_enforcement:
      enabled: true
      priority: 38
      options:
        mode: block_once
        no_lsp_mode: disable  # no plugin serves this file type? stay out of the way
```

---

#### reference_repo_freshness

| Property       | Value                      |
| -------------- | -------------------------- |
| **Config key** | `reference_repo_freshness` |
| **Priority**   | 39                         |
| **Type**       | Blocking                   |
| **Event**      | PreToolUse                 |

**Description:** Gates a `Read`, `Grep`, `Glob` or `Bash` call that reaches into a governed reference clone on whether that clone is actually up to date. The failure it prevents is silent: an agent reads a weeks-old checkout, reasons from it, and produces conclusions indistinguishable from correct ones.

**It performs no network I/O.** Everything it knows comes from the cache written by the `reference_repo_sweep` SessionStart handler, which does the fetching. A fetch here could consume the whole 30s hook socket budget on a single repo.

**Two carve-outs, both load-bearing:**

| Carve-out                  | Why                                                                                                                                               |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `git` is never intercepted | The remedy this handler PRINTS is a `git` command. A handler that blocks the command it just told you to run cannot be satisfied.                 |
| Un-checkable never blocks  | No remote, no upstream or a detached HEAD is reported once by the sweep and never gates a read — a deliberately unreachable clone stays readable. |

**Three answers, not two:**

| Answer                   | Means                                                         | Blocks?              |
| ------------------------ | ------------------------------------------------------------- | -------------------- |
| stale                    | checked, and behind or off its default branch                 | yes, per `mode`      |
| `NOT VERIFIED`           | no in-date reading exists — nobody has checked                | no, advisory only    |
| `COULD NOT BE CONFIRMED` | a sweep ran and could not reach the remote (or there is none) | never — context only |

"Nobody has checked" and "this is out of date" call for different responses; collapsing them would either cry wolf about repos that are fine or give false comfort about repos nobody looked at. Run `hooks-daemon reference-repos` to refresh and clear the first two.

The third is the quiet one. An offline sweep fetches nothing, so the commit counts come off the refs already on disk, `behind` reads 0, and every report stays silent — which reads exactly like an all-clear. The gate says it once per repo per session, at the moment of the read, and never blocks: no command makes an unreachable remote reachable.

**Configuration lives in the top-level `reference_repos:` block, not in this handler's options** — one block feeds the SessionStart sweep, this backstop and the `reference-repos` CLI, so the three cannot disagree. See `reference_repos` in the top-level configuration section for `roots`, `exclude`, `mode`, `auto_pull` and `cache_ttl_minutes`.

**Config example:**

```yaml
reference_repos:
  roots: ["untracked/repos"]
  mode: block_once   # block_once | block | advise | off
  auto_pull: true

handlers:
  pre_tool_use:
    reference_repo_freshness:
      enabled: true
      priority: 39
```

---

#### branch_creation_guard

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `branch_creation_guard` |
| **Priority**   | 40                      |
| **Type**       | Blocking                |
| **Event**      | PreToolUse              |

**Description:** Denies a git command that creates a branch (`switch -c`, `checkout -b`, `branch <name>`, `worktree add`) or an Agent dispatch with `isolation: "worktree"` while the open work branches already number `branches.wip.cap` plus `branches.wip.creation_grace` (rule `R-BRANCH-WIP-CAP`; between the cap and that point a creation only warns), a branch is at the dormancy block stage (`R-BRANCH-DORMANT`), the parked pool is past `branches.parked.cap` or holds a stale park (`R-BRANCH-PARKED-POOL`), or the merged pool is past `branches.merged.cap` or holds an unkept or lapsed merged branch (`R-BRANCH-MERGED-POOL`). Each deny lists that pool's branches with that pool's own actions (merged ones name `branch-sweep --clean`). Each `mode: warn` only warns. Starting new work without a branch name (any Agent/Task dispatch that is not read-only, and `mkplan.bash` without `--journal`) is refused by the open pool alone, at the same count (`cap + creation_grace`, block mode only); the parked and merged pools, dormancy and the ledger do not refuse it. `branch-preflight` prints that open-pool count and where it refuses. `branches.bot_owned` branches are never counted. A name already in `refs/heads` is never a creation, and a name close to an existing branch's draws a duplicate warning (`branches.duplicates.mode`) that never blocks. WorktreeCreate applies the same verdict before its `git worktree add`.

**Example trigger (at the cap):**

```bash
git switch -c another-feature
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    branch_creation_guard:
      enabled: true
      priority: 40
```

---

#### branch_pool_pressure_advisor

| Property       | Value                          |
| -------------- | ------------------------------ |
| **Config key** | `branch_pool_pressure_advisor` |
| **Priority**   | 20                             |
| **Type**       | Advisory                       |
| **Event**      | PreToolUse                     |

**Description:** Warns as a branch pool (open work, parked, merged) fills toward the point where creating a branch is refused (Plan 00619). The share used is measured against that block point: `branches.wip.cap` plus `branches.wip.creation_grace` for open work, the pool's cap for the others. At 60 percent it warns once per session, at 80 percent it warns more firmly once per session and says how a branch leaves the pool, and at 90 percent it warns on EVERY tool call, with no rate limit, until the pool drops below 90 percent. Each warning names the pool, its count against the block point, the first branch to finish or remove and its exact command. The percentages are `branches.wip.ladder` and `branches.parked.ladder` / `branches.merged.ladder` (`warn`, `strong`, `very_strong`). The same ladder is reported at session start and at the stop of the main thread; `branch_pool_pressure_prompt` says it on every prompt. Never denies, never terminal, and changes no guard's decision: the block at 100 percent stays, with no exemption. A pool whose `mode` is `off` is not counted; a pool in `mode: warn` still gets the ladder, worded as a limit that is not enforced rather than as a refusal. The ladder speaks by count only: parked and merged pools also refuse creation for a stale member whatever the count, so a small pool (a base of 9 or less never reaches the very strong level, and `branches.parked.cap: 1` goes straight from silent to the limit) can be refused while the ladder is quiet; `branch-preflight` is the authority on what is refused. A failed or unreadable branch read gives no ladder line, never a deny, in strict mode too.

```yaml
handlers:
  pre_tool_use:
    branch_pool_pressure_advisor:
      enabled: true
      priority: 20
```

---

#### gh_issue_comments

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `gh_issue_comments` |
| **Priority**   | 40                  |
| **Type**       | Blocking            |
| **Event**      | PreToolUse          |

**Description:** Ensures `gh issue view` commands request the body and the comments with `--json`. Issue comments often contain critical context, clarifications, and updates not in the issue body. Blocks the command and suggests `--json title,body,state,comments`, which returns both. `--comments` alone is not the form to use: without a terminal it prints only the comments and drops the body, and gh refuses it together with `--json`. A quoted argument that merely mentions `gh issue view` (a `--search` value) is text, not a view.

**Example trigger:**

```bash
gh issue view 123
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    gh_issue_comments:
      enabled: true
      priority: 40
```

---

#### github_issue_assignment_guard

| Property       | Value                           |
| -------------- | ------------------------------- |
| **Config key** | `github_issue_assignment_guard` |
| **Priority**   | 53                              |
| **Type**       | Blocking (terminal)             |
| **Event**      | PreToolUse                      |

**Description:** Issue-tied work needs a valid GitHub issue. Work is tied to an issue when it is a `Write`/`Edit` inside a plan folder whose `PLAN.md` header carries `**GitHub Issue**: #N`, or a `git commit` that cites `#N` and names a plan with that header. The handler asks deterministic code (`bin/hooks-daemon issue-validity`) two questions: is the issue assigned to the signed-in GitHub account, and, when `approved_issue_authors` is configured, was it opened by an approved author. Unassigned: denied with the one command to run, `bin/hooks-daemon issue-validity N --claim`, which SWITCHES the assignee to the signed-in account and verifies it is the only one (it never adds a second assignee). Assigned only to others, assigned to two or more accounts (ambiguous, even when one is yours), or an unapproved author: denied; do not work on it or claim it. A failed lookup (no `gh`, offline, not signed in) only advises, and untied work is never judged and makes no `gh` call. Ships **disabled** for client projects.

**Options:**

| Option                   | Default | Meaning                                                                                                                                                                  |
| ------------------------ | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `approved_issue_authors` | unset   | GitHub logins (case-insensitive). Unset or empty: the author check does not apply. The one home of the list: the handler, the CLI and the issue-sdlc runbook all read it |
| `auto_claim`             | `false` | `true` lets the hook claim an unassigned, otherwise valid issue itself. Default: the agent runs the CLI                                                                  |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    github_issue_assignment_guard:
      enabled: true
      priority: 53
      options:
        auto_claim: false
        approved_issue_authors: [LTSCommerce, lts-bob]
```

---

#### gh_pr_comments

| Property       | Value            |
| -------------- | ---------------- |
| **Config key** | `gh_pr_comments` |
| **Priority**   | 40               |
| **Type**       | Blocking         |
| **Event**      | PreToolUse       |

**Description:** Ensures `gh pr view` requests the body and the comments with `--json`. PR comments carry review feedback, reviewer requests and decisions that never appear in the PR body; reading the body alone routinely misses the reason the PR is open.

**Blocked:** `gh pr view 123`, `gh pr view 123 --repo owner/repo`

**Allowed:** `gh pr view 123 --json title,body,state,author,comments` (the suggested form)

Without a terminal, `--comments` alone prints only the comments and drops the PR body, and gh refuses it together with `--json`, so use the `--json` form and include `comments` in the field list. A quoted argument that merely mentions `gh pr view` is text, not a view.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    gh_pr_comments:
      enabled: true
      priority: 40
```

---

#### global_npm_advisor

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `global_npm_advisor` |
| **Priority**   | 40                   |
| **Type**       | Advisory             |
| **Event**      | PreToolUse           |

**Description:** Provides non-blocking advice when global npm/yarn packages are installed (`npm install -g`, `yarn global add`). Suggests using `npx` as a modern alternative that avoids global namespace pollution and version conflicts.

**Example trigger:**

```bash
npm install -g typescript
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    global_npm_advisor:
      enabled: true
      priority: 40
```

---

#### plan_close_approval

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `plan_close_approval` |
| **Priority**   | 43                    |
| **Type**       | Blocking              |
| **Event**      | PreToolUse            |

**Description:** Makes a human's approval to close a plan a REAL, configurable gate instead of a sentence in a workflow document nobody enforces (Plan 00367). With `plan_workflow.close_requires_human_approval: true`, a Write/Edit that flips a `PLAN.md` `**Status**:` to Complete, Cancelled or Superseded is denied with a reason that names the key and the human's route. Only the FLIP is gated: a plan a human already closed stays editable (archive move, index row, a late journal pointer).

**Fires when:** the key is true, `plan_workflow.enabled` is true, and a Write or Edit targets a file named `PLAN.md` under the configured plan directory whose would-be content carries a terminal status the current file does not. With the key false (the shipped default) the handler never matches and a fully completed plan is closed by the agent that completed it.

**The human's route:** edit the `**Status**:` header themselves outside Claude, or run `hooks-daemon approve-plan-close NNNNN`, which records a one-shot marker under the daemon's untracked directory (`untracked/plan-close-approvals/NNNNN.approved`) that the very next terminal flip of THAT plan consumes. The command refuses a number that names no active plan folder, and notes when the key is off (the marker would sit unconsumed).

**Config example:**

```yaml
plan_workflow:
  enabled: true
  close_requires_human_approval: true   # default false

handlers:
  pre_tool_use:
    plan_close_approval:
      enabled: true
      priority: 43
```

---

#### plan_qa_edit

| Property       | Value          |
| -------------- | -------------- |
| **Config key** | `plan_qa_edit` |
| **Priority**   | 44             |
| **Type**       | Blocking       |
| **Event**      | PreToolUse     |

**Description:** Lints every Write/Edit of a `PLAN.md` under the plan directory in real time, running the plan QA edit-stage checks against the content the file *would* have after the tool call (for Edit, the old/new replacement is applied to the current file first). Single-file invariants only -- cross-file checks belong to `plan_qa_commit_gate` and `plan_qa_sweep`.

**Fires when:** a Write or Edit targets a file named `PLAN.md` inside the configured plan directory (`plan_workflow.directory`, default `CLAUDE/Plan`), a journal file under a plan's `JOURNAL/`, or the plan-index `README.md` at the plan directory root. A path matching the project-wide `daemon.exclude_paths` is never linted (see [Path Exclusion](#path-exclusion-exclude_paths)).

**Enforcement mode:** honours `plan_workflow.qa.edit_mode` (`block` | `warn` | `off`, default `block`). In `block`, block-level findings on new material deny the tool call with the exact remediation; `warn` downgrades everything to advisory context; `off` disables the handler. Plans listed in `legacy_plan_allowlist` only ever advise.

**Block-level checks (new material):** a parseable `**Status**:` line must exist (`status-line-present`); the token must be one of Not Started, In Progress, Complete, Blocked, Cancelled, Superseded, Dormant (`status-enum-and-date`); the header must not contradict an all-ticked body (`header-body-coherence`); tasks must use the template grammar `- [ ] ⬜ **Task N.N**:` rather than ad-hoc markers (`task-grammar`). Advisory-level checks cover missing Created/Owner/Priority headers, a terminal status set while the folder is still in the plan root, edits to archived plans, and backticked `src/...` paths that no longer exist.

**The plan index (`README.md`) is linted against THREE rules:** `index-row-length` -- every line must stay under 500 characters, because an index row is a pointer (a link, a status and one clause), not a summary duplicated from the linked `PLAN.md`. Only an edit that makes the index worse blocks (a new over-long line, or a longer worst offender), so an index that already has one stays editable, including by the edit that fixes it. The limit is not configurable: it is shared with the batch guard `tests/integration/test_plan_index_navigability.py`, which asserts a fixed ceiling, and two guards over one rule must read one number. `index-no-log` (advisory, on all three plan QA surfaces) flags a bullet written in LOG grammar -- a bold "Before that"/"Prior to that"/"Previously" lead-in, or a bold ISO date -- because the index has twice re-grown a stacked reconciliation ledger of past recounts instead of stating current truth; history belongs in git or in the relevant plan's `JOURNAL/`. `plan-stats-arithmetic` (advisory at edit, blocking at commit) checks that the statistics' closing self-check agrees with the figures above it, naming the line; the edit only advises because updating those figures takes more than one edit. No plan-document rule applies to the index -- it has no `**Status**:` line and needs none.

**Policy configuration:** all three plan QA surfaces (this handler, `plan_qa_commit_gate`, `plan_qa_sweep`) plus the `plan-qa` CLI share ONE policy block under the top-level `plan_workflow.qa` key -- not per-handler `options`:

```yaml
plan_workflow:
  enabled: true
  directory: CLAUDE/Plan
  close_requires_human_approval: false  # true: a human closes plans (plan_close_approval)
  qa:
    enabled: true               # master switch for all plan QA surfaces
    completed_dir: Completed     # archive dir for completed plans
    cancelled_dir: Cancelled     # archive dir for cancelled plans (null = use completed_dir)
    edit_mode: block             # Stage 1 edit lint: block | warn | off
    commit_gate_mode: warn       # Stage 2 commit gate: block | warn | off
    sweep_mode: advise           # Stage 3 session sweep: advise | off
    require_terminal_date: false # require (YYYY-MM-DD) qualifier on terminal statuses
    staleness_days: 30           # nag active plans with no commit in N days
    legacy_plan_allowlist: []    # plan numbers held to advise-only (grandfathered)
    collision_allowlist: []      # historic duplicate plan numbers to tolerate
    extra_root_files: []         # extra non-plan filenames allowed at the plan root
    journal:                     # per-plan journalling (Plan 00163)
      enabled: true              # master switch for all journal checks
      mode: advise               # advise | block | off (only naming honours block)
      dir_name: JOURNAL           # journal sub-directory name inside a plan folder
      freshness_days: 3          # nag a plan whose newest journal entry is older than N days
      enforce_on_completion: false
      grandfather_before: 0      # plans below this number are never nagged for a JOURNAL/
      today_only_mode: block     # advise | block | off (Plan 00197; independent of `mode`)
    plan_doc_size:               # tiered read-cost limits on PLAN.md (Plan 00190)
      enabled: true              # master switch for the plan-doc-size check
      advisory_bytes: 18000      # first nudge (~4,500 tokens)
      advisory_lines: 350
      warning_bytes: 25000       # escalated wording (~6,300 tokens)
      warning_lines: 500
      block_bytes: 35000         # edits denied above this (~8,800 tokens)
      block_lines: 900
```

`plan_doc_size` bounds **plan documents only**. A `PLAN.md` is read in full at
the start of every session that touches the plan, so its size is a recurring
context cost; a `JOURNAL/` entry file is only ever tailed, grepped or read by a
sub-agent, so journals -- and the plan-index `README.md` -- are exempt at any
size. Each tier trips on `bytes > B OR lines > L`, since a long thin plan and a
short dense one cost the same to read. Tiers must increase strictly on both
axes or config validation FAILS FAST, because a non-monotonic setting silently
disables a tier.

Only the top tier denies, and only for an edit that makes the problem worse: an
edit must GROW the file to be blocked. Shrinking is silent (that is the remedy
in progress) and a same-size edit such as ticking a checkbox only advises, so
an already-oversized plan can always be updated and refactored down. Beyond
that, plans in `legacy_plan_allowlist` only ever advise, and a file declaring
`<!-- MUST_EXCEED_PLAN_SIZE_BECAUSE: <reason> -->` is downgraded to advice. The
remediation always names three remedies, listed in this order -- extract
durable-but-current detail into a named supporting document in the plan
folder (the most common correct answer), relocate dated narrative into
`JOURNAL/`, or split an over-scoped plan -- and never suggests deleting
content. When the plan folder has no supporting documents at all, the
remediation also appends a folder-shape HINT (never an assertion) to check
whether the bulk is detail wanting a name. See
[CLAUDE/PlanJournalling.md](../../CLAUDE/PlanJournalling.md) for the full
PLAN-vs-supporting-doc-vs-JOURNAL contract.

`extra_root_files` is an ADDITIVE allowlist layered on top of the built-in
accepted set (`README.md`, `CLAUDE.md`, `mkplan.bash`, `_TEMPLATE_.md`,
`_JOURNAL_TEMPLATE_.md`, `_planlib.inc.bash`): list any legitimately-placed
non-plan file of your OWN at the plan root here so the `structure-archive-dirs`
check does not report it as a stray file (a bespoke sourced helper script,
say). Matching is by exact filename; the default empty list is byte-identical
to prior behaviour. `_planlib.inc.bash` -- see below -- is now itself a
built-in member of the accepted set, so a project no longer needs this
allowlist just to deploy it.

The `journal` sub-block governs per-plan journalling (Plan 00163): each plan
folder may carry a `JOURNAL/` of append-only entry files
(`YYYY-MM-DD/HHMMSSZ-<category>-<hex>.md`, one per entry, written by
`mkplan.bash --journal`; existing `NNNNN-Journal-YY-MM-DD.md` day-files stay
valid and read-only). Seven checks ride the existing plan QA
surfaces (no new handler): `journal-dayfile-naming` + `journal-append-only`
(edit stage, ADVISE), `journal-folder-present` + `journal-freshness` (sweep
stage, ADVISE), `journal-entry-with-progress` + `journal-completion-entry`
(commit stage, ADVISE), and `journal-dayfile-is-today` (edit stage, **BLOCK by
default** — Plan 00197). `journal-entry-with-progress` advises when a commit
changes a plan's PLAN.md tasks but stages no journal entry (an entry the same
command writes counts: `mkplan.bash --journal N ... && git add <plan> && git commit`,
all joined by `&&`, with the `git add` covering the plan's journal directory
where it runs and the commit not naming paths that leave it out; the
`plan-shrink-without-journal` and `journal-completion-entry` checks honour it too);
`journal-completion-entry` advises when a commit flips a plan to a terminal
status without a closing journal entry — the latter is OPT-IN, firing only
when `enforce_on_completion: true`.

`journal-dayfile-naming` validates grammar (entry files and legacy day-files),
plan-number coherence and calendar validity only; it does NOT judge recency or
mutation. `journal-dayfile-is-today` closes existing journal files: a
Write/Edit to a journal file that already exists (an entry file, or a legacy
day-file) is blocked, as is creating a legacy day-file dated anything other than
TODAY, with a remediation pointing at `mkplan.bash --journal`. Removing only
conflict markers, or restoring the committed bytes, stays clean. It also has a
COMMIT half: a staged modification or deletion of an entry file, or a rename
whose content changed, is blocked (a pure rename is clean). The split keeps the
two checks from ever giving contradictory advice about one file. `journal-dayfile-naming` may
ratchet to BLOCK via `mode: block`; `journal-dayfile-is-today` has its own
independent `today_only_mode` knob (default `block`) rather than sharing
`mode`, because unlike the rest of the journalling feature it does not ship
advise-first — the failure mode it defends against (an agent silently logging
against the wrong day) is exactly what "yesterday is fine" used to permit.

`journal.mode` and `journal.today_only_mode` are both a CEILING, not a
guarantee — each is **subordinate to the surface mode**. A journal blocker
only denies when the owning surface mode is also `block`: with `edit_mode: warn` (the documented rollout posture) either mode set to `block` degrades to
an advisory, and `edit_mode: off` disables every journal edit check outright
regardless of `journal.enabled`. Set the surface mode first, then ratchet
`journal.mode` / `journal.today_only_mode`.

Set
`grandfather_before` to the plan number at which your project adopted
journalling so pre-existing journal-less plans are never nagged (no backfill),
and `freshness_days` to nag a quiet `JOURNAL/` sooner than the 30-day plan
staleness window. See
[CLAUDE/PlanJournalling.md](../../CLAUDE/PlanJournalling.md) for the entry
grammar, append-only discipline, and the POLICY-vs-CONVENTION split.

**`plan_workflow.scripts`** (Plan 00213 Phase 2, adopted from an externally
proposed `planlib` library) is a SEPARATE, sibling config block under
`plan_workflow` -- not part of `plan_workflow.qa`. When
`plan_workflow.scripts.enabled` is true (and the parent `plan_workflow.enabled`
is also true), the daemon deploys `_planlib.inc.bash` -- a sourced bash
library of safety-critical primitives for plan-folder ORCHESTRATOR scripts an
operator runs from their own terminal (deploy/verify/triage scripts filed
inside a plan folder): script-relative boundary-bounded repo-root resolution,
a tee'd run log with a deterministic drain, ssh-agent key loading, and a
state-change gate. It ships through the SAME idempotent seam as `mkplan.bash`
(daemon-owned, overwritten on every redeploy), but at file mode `0644` --
never `0755` -- because it is SOURCED, not executed.

```yaml
plan_workflow:
  enabled: true
  scripts:
    enabled: false          # ships OFF; deploys _planlib.inc.bash when true
    root_marker: ""         # REQUIRED when enabled -- NO default (see below)
    delegate: ""            # optional: project-relative command runner
    check_flag: "--check"   # dry-run flag threaded into delegated commands
    force_color_var: ""     # optional: env var forced to 1 on a real TTY
    scrubber: ""            # optional: project-relative secret scrubber
    track_run_logs: false   # require scrubber; quarantine unscrubbed logs
```

`root_marker` names the file that marks your project's repository root for
the library's upward filesystem walk (e.g. `pyproject.toml`, `go.mod`,
`ansible.cfg`). There is deliberately **no default**: a wrong default
silently resolves to *some* directory and a deployed script then operates on
the wrong repository without complaint -- the exact incident class the
library exists to prevent. Setting `enabled: true` without `root_marker` (or
setting `root_marker: ".git"`, which is the walk's BOUNDARY rather than a
valid marker) FAILS config validation at daemon start, not at first live
script run.

This is not a universally-recommended feature -- it is for a project whose
`CLAUDE/Plan/` folders contain operator-run deploy/verify/triage scripts
against live infrastructure (Ansible, Kubernetes, bespoke ops tooling). A
pure software-development project has nothing to point it at.

The handler itself is enabled/prioritised in the usual place:

```yaml
handlers:
  pre_tool_use:
    plan_qa_edit:
      enabled: true
      priority: 44
```

**CLI:** lint any file on demand with `.claude/hooks-daemon/bin/hooks-daemon plan-qa --lint <PLAN.md>` (add `--json` for machine-readable output).

---

#### conflict_marker_commit_gate

| Property       | Value                         |
| -------------- | ----------------------------- |
| **Config key** | `conflict_marker_commit_gate` |
| **Priority**   | 42                            |
| **Type**       | Blocking                      |
| **Event**      | PreToolUse                    |

**Description:** Denies a commit when a line it ADDS carries a merge-conflict
marker, naming each `file:line`. Two spellings count: git's raw column-0
markers, and the disguise the markdown formatter gives them (the opener
escaped wherever it lands, even mid-heading or in a blockquote, list item or
table cell; the closer as a seven-deep blockquote). A line of seven `=` or
seven `|` counts only between an opener and a closer, so a setext heading
underline is not a marker. A deep blockquote counts on its own only in the
shape git writes a closer (exactly seven deep, at most a one-word label), so
an email-style quote is not a marker. A path's `conflict-marker-size`
attribute sets the run length, and a text file marked `-diff` or `binary` is
still read. A marker already in history never blocks an unrelated edit, and
deleting one is never blocked. The text of a protected file's marker line is
withheld from the deny.

**Fires when:** a Bash command runs `git commit` (not `--dry-run`), `git am`,
or `git merge|cherry-pick|revert|rebase --continue`, however it is wrapped
(`sudo`, `env`, `eval`, `sh -c`, a subshell). It reads what the command
records: the index, the working tree for `commit -a`, the named paths for a
pathspec commit (plus the index with `-i`), in the repository an earlier `cd`
or `git -C` names.

**A commit it cannot check is ALLOWED with an advisory** (log line
`UNKNOWN-VERDICT`), naming the reason and the
`git -C /absolute/path/to/repo commit` rephrase. That covers a directory
built by an expansion, `cd -`, `popd`, `--git-dir`, `--work-tree`,
`GIT_DIR`, `GIT_INDEX_FILE`, `--pathspec-from-file`, `git am <patch>`, a
directory outside any repository, a git timeout and any git error. A marker
it did find still denies, whatever else in the same command or scan could
not be read.

**Options:**

| Option          | Type        | Default | Description                                                                                                                                        |
| --------------- | ----------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `exclude_paths` | `list[str]` | `[]`    | Gitignore-style globs for files that must hold a documented marker example. Unioned with `daemon.exclude_paths`. A fenced example is still judged. |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    conflict_marker_commit_gate:
      enabled: true
      priority: 42
      options:
        exclude_paths:
          - "docs/examples/merge-conflict.md"
```

---

#### staged_lint_gate

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `staged_lint_gate`        |
| **Priority**   | 43                        |
| **Type**       | Blocking (ships advisory) |
| **Event**      | PreToolUse                |

**Description:** On a `git commit` Bash command, runs the CHEAP/syntax tier of
each staged Added/Copied/Modified file's `LintStrategy` (`python -m py_compile`, `bash -n`, `go vet`, `php -l`, …) -- never the deeper `extended`
linter. This is the backstop half of Plan 00268: `lint_on_edit` only ever sees
a file at the moment `Write`/`Edit` touches it, so a file that reaches the
index by any OTHER route (`git add` of something written earlier in the
session, a merge, a commit of pre-existing changes) is never linted before it
lands. This handler catches that at the one point guaranteed to see it -- the
commit itself.

**Staged workflows** (Plan 00621): a file directly in `.github/workflows/` has
no syntax tier; it is run through the optional `actions-qa check --file` linter
on the working-tree copy. Only its findings exit (1) is a failure; any other
exit, a missing linter or a timeout never affects the commit.

**Time limit:** all files of one commit share 5 seconds, or less when the rest of
the chain has used up the time. A file the time ran out on is named as not
checked and never blocks.

**Fires when:** a Bash command's command string contains a `git commit`
invocation in any segment (evasion-resistant via `GIT_INVOCATION`/`ENV_PREFIX`
-- `git -C <path> commit`, `env git commit`, and line-continued spellings are
all recognised). Commits inside nested/vendor repos or foreign worktrees are
exempt.

**Enforcement mode:** `mode: warn` (default) renders a failing file's cheap
syntax diagnosis as advisory context; `mode: block` denies the commit with the
same diagnosis as the reason. Above `max_files` staged lintable files (default
20\) the WHOLE check stands down with an advisory naming how many files were
skipped, rather than linting a subset silently.

**Options:**

| Option      | Type  | Default | Description                                                          |
| ----------- | ----- | ------- | -------------------------------------------------------------------- |
| `mode`      | `str` | `warn`  | `warn` injects advisory context naming each failure; `block` denies. |
| `max_files` | `int` | `20`    | Stand down the whole check above this many staged lintable files.    |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    staged_lint_gate:
      enabled: true
      priority: 43
      options:
        mode: warn
        max_files: 20
```

---

#### plan_qa_commit_gate

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `plan_qa_commit_gate` |
| **Priority**   | 44                    |
| **Type**       | Blocking              |
| **Event**      | PreToolUse            |

**Description:** On a `git commit` Bash command, evaluates the *staged* tree against the cross-file plan QA invariants that a single-file edit hook cannot see -- index-at-birth, terminal-state atomicity, number collisions, row/folder bijection, statistics recount, counter sanity, and commit-message hygiene -- at exactly the moment the drift would otherwise become history.

**Fires when:** a Bash command tokenises to a `git commit` (shlex-parsed, so quoted prose like `echo 'git commit'` never false-positives). Commits inside nested/vendor repos or foreign worktrees are exempt, and a missing plan directory degrades to a structural warning rather than crashing the chain. Findings about a plan path matching the project-wide `daemon.exclude_paths` are dropped (see [Path Exclusion](#path-exclusion-exclude_paths)); the tree itself is still scanned whole, so index-wide invariants such as `stats-recount` keep seeing every folder.

**Enforcement mode:** honours `plan_workflow.qa.commit_gate_mode` (`block` | `warn` | `off`, default `warn`). In `warn` (the rollout default) findings render as advisory context -- read them and amend the commit content before it lands; `block` denies the commit with a diffable TODO list of what the commit must also contain; `off` disables the gate.

**Invariants checked:** creating a plan folder ⇒ the same commit stages its README index row (`index-at-birth`) with a number from the git counter / `mkplan.bash` (`counter-sanity`, `no-new-collisions`); flipping a plan to Complete/Cancelled/Superseded ⇒ the same commit contains the `git mv` into the archive dir plus the README row and statistics update (`terminal-state-atomic`); a `PLAN.md` staged under an archive dir must carry a terminal status in its STAGED content, not merely in the worktree file — `git mv` stages a rename using the index's existing blob, so a status flip made in the worktree but never re-`git add`ed can land a non-terminal status inside `Completed/`/`Cancelled/` (`archived-status-coherence`); every folder has a README row in the section matching its location and every row link resolves (`row-folder-bijection`, `stats-recount`; a row is a top-level bullet under a `##` section, either `- [NNNNN: Title](NNNNN-name/PLAN.md) - status` or `- **NNNNN** - status`, and markdown table rows are not read as index rows); every line of the README index stays under 500 characters (`index-row-length`); a commit staging the README keeps its statistics' closing self-check in agreement with the figures above it (`plan-stats-arithmetic`); no two entries in one niggles ledger share a number, either as `PLAN.md`/`STATUS-INDEX.md` rows headed `N<number>` or as `### N<number> —` write-up headings in `NIGGLES.md`/`PLAN.md` (a `### N<number> reopened —` heading keeps its number), though a new ledger may restart the count (`niggle-number-unique`); a commit claiming `Plan NNNNN` that stages src/test/config changes should also touch that plan's PLAN.md (`same-commit-plan-doc`), and plans are referenced as `Plan NNNNN:` (`plan-ref-format`).

**Policy configuration:** shares the top-level `plan_workflow.qa` block documented under [`plan_qa_edit`](#plan_qa_edit).

**CLI:** check the staged tree any time without committing with `.claude/hooks-daemon/bin/hooks-daemon plan-qa --check-staged`.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    plan_qa_commit_gate:
      enabled: true
      priority: 44
```

---

#### plan_time_estimates

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `plan_time_estimates` |
| **Priority**   | 40                    |
| **Type**       | Blocking              |
| **Event**      | PreToolUse            |

**Description:** Blocks time estimates in plan documents. Detects patterns like "Estimated Effort: 2 hours", "Target Completion: 2026-01-15" and prevents them from being written to plan files. Time estimates from LLMs are unreliable.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    plan_time_estimates:
      enabled: true
      priority: 40
```

---

#### plan_workflow

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `plan_workflow` |
| **Priority**   | 45              |
| **Type**       | Advisory        |
| **Event**      | PreToolUse      |

**Description:** Provides guidance when creating plan files in the `CLAUDE/Plan/` directory. Reminds about plan structure, templates, and workflow standards.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    plan_workflow:
      enabled: true
      priority: 45
```

---

#### docs_qa_edit

| Property       | Value          |
| -------------- | -------------- |
| **Config key** | `docs_qa_edit` |
| **Priority**   | 47             |
| **Type**       | Blocking       |
| **Event**      | PreToolUse     |

**Description:** Lints every Write/Edit of a documentation-scoped file in real time, running the docs QA EDIT-stage checks against the content the file *would* have after the tool call. Ships as the write-time half of the documentation SSoT enforcement system (`CLAUDE/DocumentationStrategy.md`); the cross-file half is [`docs_qa_commit_gate`](#docs_qa_commit_gate) and the whole-corpus half is [`docs_qa_sweep`](#docs_qa_sweep).

**Fires when:** a Write/Edit targets a file in-scope for the doc corpus (the two audience trees `documentation.trees.agent`/`documentation.trees.human`, `.claude/rules`, `.claude/skills`, `.claude/agents`, a root-level `.md`, a path declared in `documentation.qa.generated_docs`, or any sub-folder `CLAUDE.md` regardless of tree). A path matching the project-wide `daemon.exclude_paths` is outside that scope entirely, whichever arm would otherwise admit it (see [Path Exclusion](#path-exclusion-exclude_paths)). So is a file in a nested separate git checkout (a vendored clone, a submodule, another repository's linked worktree) and a gitignored file, matching the sweep; this repository's own worktrees stay in scope, and a file git cannot judge stays in scope.

**Enforcement mode:** honours `documentation.qa.edit_mode` (`warn` | `block`, default `warn`) as the default for checks without a `check_modes` override.

**Checks:** `pointer-resolves` (a plain markdown link whose target file does not exist — block-eligible only for a link NEW in this edit; a target naming a plan folder is re-resolved by plan NUMBER across the plan tree when the literal path fails, so an archived plan is found rather than reported dead, and the resulting "has moved" advisory is never block-eligible and is silent from an archived plan, a `JOURNAL/` day-file or a live `PLAN.md`), `generated-doc-hand-edit` (hand-editing a file `documentation.qa.generated_docs` declares — regenerate it instead), `rules-file-shape` (`.claude/rules/*.md` must stay pointer-only: no fences, tables, numbered procedures or `ssot-quote` blocks, and a 15-line body budget — block-eligible only when an edit adds a violation or grows an already-over-budget body), `quote-drift` (an `<!-- ssot-quote: file.md#anchor -->` block whose body no longer matches its source section, or whose source is missing entirely), `at-import-census` (an `@path.md` import outside `documentation.qa.resident_at_imports` — block-eligible only for an import NEW in this edit), `module-doc-budget` (a sub-folder `CLAUDE.md` outside the two canonical roots gets a line budget: unregistered stays advisory-only under ~40 lines, a doc listed in `documentation.qa.registered_module_docs` gets a larger block tier instead, worse-only).

Every block-eligible check honours `documentation.qa.grandfather_allowlist` — a matching path is held to ADVISE-only regardless of mode (R12).

**Policy configuration:** all three docs QA surfaces (this handler, `docs_qa_commit_gate`, `docs_qa_sweep`) plus the `docs-qa` CLI share ONE policy block under the top-level `documentation` key — not per-handler `options`:

```yaml
documentation:
  enabled: true                # master switch for the docs QA HANDLERS (CLI always runs)
  trees:
    agent: CLAUDE               # root of the agent-facing (verbose) tree
    human: docs                 # root of the human-facing (terse) tree
  qa:
    edit_mode: warn              # Stage 1 EDIT lint: warn | block
    commit_gate_mode: warn       # Stage 2 STAGED commit gate: warn | block
    sweep_mode: advise           # Stage 3 SessionStart sweep: advise | off
    check_modes: {}              # per-check override, e.g. {rules-file-shape: block}
    grandfather_allowlist: []    # file globs held to advise-only forever (R12)
    generated_docs:               # manifest of generated docs (R10)
      - glob: ".claude/HOOKS-DAEMON.md"
        generator: "bin/hooks-daemon generate-docs"
    registered_module_docs: []   # sub-CLAUDE.md files that ARE a canonical home (R7d)
    resident_at_imports:         # the @-import allowlist (R6)
      - "CLAUDE.md"
```

`documentation.enabled` gates only the three HANDLERS — the `docs-qa` CLI always runs regardless, since an explicit invocation is consent. `generated_docs` is pre-seeded with the daemon's own `.claude/HOOKS-DAEMON.md` entry; extend it for a project's own generated docs. `resident_at_imports` defaults to `["CLAUDE.md"]` — the deliberate resident set an `@`-import from root `CLAUDE.md` is exempt from `at-import-census`.

The handler itself is enabled/prioritised in the usual place:

```yaml
handlers:
  pre_tool_use:
    docs_qa_edit:
      enabled: true
      priority: 47
```

**CLI:** lint any file on demand with `.claude/hooks-daemon/bin/hooks-daemon docs-qa --lint <file>` (add `--json` for machine-readable output).

---

#### docs_qa_commit_gate

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `docs_qa_commit_gate` |
| **Priority**   | 47                    |
| **Type**       | Blocking              |
| **Event**      | PreToolUse            |

**Description:** On a `git commit` Bash command, evaluates the *staged* tree against the cross-file docs QA invariants a single-file edit hook cannot see.

**Fires when:** a Bash command tokenises to a `git commit`. Commits inside nested/vendor repos or foreign worktrees are exempt. A staged markdown file matching the project-wide `daemon.exclude_paths` never enters the staged view (see [Path Exclusion](#path-exclusion-exclude_paths)).

**Enforcement mode:** honours `documentation.qa.commit_gate_mode` (`warn` | `block`, default `warn`). In `warn` (the rollout default) findings render as advisory context — read them and amend the commit content before it lands; `block` denies the commit.

**Checks:** `pointer-resolves` (a new dead link in a staged documentation file) and `quote-drift` (a staged `ssot-quote` block that no longer verifies against its source) are block-eligible. `rules-file-orphan-shrink` (advisory-only) flags a staged `.claude/rules/*.md` shrink with no staged growth anywhere in the canonical agent tree, a mechanical approximation of the "promote then thin" transition rule. `plan-promotion-disposition` (advisory-only) flags a staged terminal-status flip of a `PLAN.md` whose folder has supporting docs, where the staged closing journal entry mentions none of PROMOTE/HISTORICAL/DELETE.

`generated-doc-hand-edit` deliberately has no STAGED-stage check — EDIT catches a hand-edit the moment it happens and SWEEP catches anything already on disk at the next session start, so a commit-time check would only restate one of those two.

**Policy configuration:** shares the top-level `documentation` block documented under [`docs_qa_edit`](#docs_qa_edit).

**CLI:** check the staged tree any time without committing with `.claude/hooks-daemon/bin/hooks-daemon docs-qa --check-staged`.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    docs_qa_commit_gate:
      enabled: true
      priority: 47
```

---

#### dispatch_declaration

| Property       | Value                                       |
| -------------- | ------------------------------------------- |
| **Config key** | `dispatch_declaration`                      |
| **Priority**   | 48                                          |
| **Type**       | Advisory (Blocking in opt-in `strict` mode) |
| **Event**      | PreToolUse                                  |

**Description:** On a `Task` tool dispatch, checks the prompt for a file-handoff declaration — either the plan folder the subagent is working in, or an explicit "not plan work" statement paired with a declared file destination. A subagent's final message travels back over a bounded-size wire channel that can silently elide an oversized inline report in the MIDDLE, so a coordinator can receive what looks like a complete report while content is missing (Plan 00307). Declaring a file destination up front is the dispatch-time half of the fix; [`subagent_report_size_blocker`](#subagent_report_size_blocker) is the return-time half.

**Default destination:** the dispatching plan's folder. Its `subagent-reports/{yymmdd}-{agent-name}-{model}.md` is tracked by git and committed with the plan. `fallback_report_dir` is gitignored, so it is the fallback only when no plan applies: a report written there is lost when the container goes.

**Fires when:** the dispatched prompt names neither a plan-folder path (`CLAUDE/Plan/NNNNN-name/`, or the project's configured plan directory) nor the `not plan work` phrase plus a declared write/save/report/output/store destination. Separately, a prompt that names a plan folder but declares a destination under `fallback_report_dir` gets an advisory naming that plan's `subagent-reports/` instead.

**Enforcement mode:** advisory by default — injects the contract as `additionalContext` and still allows the dispatch. `options.strict: true` denies an undeclared dispatch instead. The plan-work-to-fallback advisory is never a deny, in either mode.

**Options:**

| Option                | Type   | Default                    | Description                                                                       |
| --------------------- | ------ | -------------------------- | --------------------------------------------------------------------------------- |
| `strict`              | `bool` | `false`                    | When true, denies a dispatch that declares neither destination shape.             |
| `fallback_report_dir` | `str`  | `untracked/agent-reports/` | Gitignored directory for dispatches with no plan; plan work sent here is advised. |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    dispatch_declaration:
      enabled: true
      priority: 48
      options:
        strict: false
        fallback_report_dir: "untracked/agent-reports/"
```

---

#### branch_reject_dispatch_gate

| Property       | Value                         |
| -------------- | ----------------------------- |
| **Config key** | `branch_reject_dispatch_gate` |
| **Priority**   | 59                            |
| **Type**       | Blocking (terminal)           |
| **Event**      | PreToolUse                    |

**Description:** Guards the dispatch of the branch-reject reviewer agent (rule `R-BRANCH-REJECT-DISPATCH`, Plan 00620). It admits a reviewer dispatch only with the exact prompt `hooks-daemon branch-reject request` printed, once per nonce, on Opus or above, as a fresh (not resumed, not forked) agent of the current shipped definition. On admission it records the dispatch. It denies the reviewer type with any other prompt, and a review prompt sent under any other agent type. A failure to judge denies. It sits at 59, after every other handler that can deny an `Agent` call, because its allow records the dispatch and a later deny would burn the nonce. Disabling it fails closed: no dispatch is recorded, so no verdict can chain.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    branch_reject_dispatch_gate:
      enabled: true
      priority: 59
```

---

#### npm_command

| Property       | Value         |
| -------------- | ------------- |
| **Config key** | `npm_command` |
| **Priority**   | 50            |
| **Type**       | Blocking      |
| **Event**      | PreToolUse    |

**Description:** Enforces the use of `llm:` prefixed npm script commands and blocks direct `npx` tool usage. Maps common npm commands to their `llm:` equivalents (e.g., `npm run build` should be `npm run llm:build`).

**Config example:**

```yaml
handlers:
  pre_tool_use:
    npm_command:
      enabled: true
      priority: 50
```

---

#### markdown_organization

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `markdown_organization` |
| **Priority**   | 35                      |
| **Type**       | Blocking                |
| **Event**      | PreToolUse              |

**Full documentation:** [`docs/guides/handlers/markdown_organization.md`](handlers/markdown_organization.md)

Enforces markdown file organization rules, plan tracking, allowed paths, and monorepo support. To allow extra locations, prefer the additive `extra_allowed_markdown_paths` option over the legacy `allowed_markdown_paths` full override. See per-handler docs for all options, monorepo interaction, and examples.

**Key options** (the full set is in the per-handler doc linked above):

| Option                          | Type        | Default | Description                                                                                                                                                                                                                                                                                                                                                   |
| ------------------------------- | ----------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `extra_allowed_markdown_paths`  | `list[str]` | `[]`    | Additive allowlist of extra locations where markdown may be written. Prefer this over the legacy full override.                                                                                                                                                                                                                                               |
| `allowed_markdown_paths`        | `list[str]` | builtin | Legacy FULL override of the allowed-location list. Setting it discards the built-in defaults.                                                                                                                                                                                                                                                                 |
| `allow_untracked_claude_memory` | `bool`      | `false` | **Blocking behaviour switch.** When `false` (default), writing to Claude auto-memory files (`~/.claude/projects/*/memory/*.md`) is BLOCKED — via Write/Edit *and* via bash redirect/`tee` side-doors. Reading memory stays allowed so existing memory can be migrated out. Set `true` to restore the pre-policy behaviour and permit untracked memory writes. |

The default of `false` is deliberate: durable knowledge belongs in tracked project docs (`CLAUDE.md`, `.claude/rules/*.md`, `docs/`), where teammates and code review can see it — not in per-developer untracked memory.

```yaml
handlers:
  pre_tool_use:
    markdown_organization:
      enabled: true
      priority: 35
      options:
        allow_untracked_claude_memory: false
        extra_allowed_markdown_paths:
          - "design-notes/**"
```

---

#### remote_docs_provenance

| Property       | Value                    |
| -------------- | ------------------------ |
| **Config key** | `remote_docs_provenance` |
| **Priority**   | 36                       |
| **Type**       | Blocking                 |
| **Event**      | PreToolUse               |

Denies a markdown `Write`/`Edit` inside the remote-docs tree whose content lacks valid provenance frontmatter: `source_url`, `fetched_at`, `fidelity`, `source_sha256`, `licence` and `stale_after`. Only the ADDED text is judged on an `Edit`, so removing content is never blocked.

That tree is **captured, not authored** — use `hooks-daemon remote-docs add <url>` to vendor a page and `remote-docs refresh` to pick up upstream changes. Hand-editing a vendored document silently falsifies its recorded `fidelity`, which is what separates a citable corpus from a cache.

Capture prefers `agent-browser read` when a usable `agent-browser` is on `PATH`, because it negotiates markdown, retries with `.md` and consults `llms.txt` — better source material than a generic GET. Those captures record `fidelity: converted` (the text is extracted, not the response body). Without it, capture falls back to a plain HTTPS GET, records `fidelity: verbatim`, and prints a warning.

The deny names every invalid field at once rather than one per retry. The tree location follows `documentation.trees.remote` (default `remote-docs/`).

```yaml
handlers:
  pre_tool_use:
    remote_docs_provenance:
      enabled: true
      priority: 36
```

---

#### remote_docs_commit_gate

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `remote_docs_commit_gate` |
| **Priority**   | 38                        |
| **Type**       | Blocking                  |
| **Event**      | PreToolUse                |

Denies a `git commit` that would stage a remote-docs markdown file without valid provenance frontmatter. This is the backstop for `remote_docs_provenance`, which keys on `Write`/`Edit` and therefore cannot see a file authored through Bash — a heredoc, `>`, `>>` or `tee`. Whatever route a file took to disk, it cannot enter history unattributed.

Every offending file is named at once with its specific problem, so a bulk import is one fix rather than one retry per file. Deletions are never blocked: removing a bad document must not be harder than adding one. A commit it cannot inspect (no repository, unreadable index) is allowed rather than blocked.

```yaml
handlers:
  pre_tool_use:
    remote_docs_commit_gate:
      enabled: true
      priority: 38
```

---

#### expected_version_commit_gate

| Property       | Value                          |
| -------------- | ------------------------------ |
| **Config key** | `expected_version_commit_gate` |
| **Priority**   | 48                             |
| **Type**       | Blocking                       |
| **Event**      | PreToolUse                     |

Denies a `git commit` that brings a key into `.claude/hooks-daemon.yaml` which the release in its own `daemon.expected_version` refuses (`R-CONFIG-AHEAD-OF-PIN`). Every other checkout installs that release, and its daemon does not start with such a key. The pin and the keys are read from the text the commit records, so a commit that carries an upgraded pin and the new key together passes.

Allowed with a note: a key the config had ahead of its pin already, a handler the pinned release does not know (its daemon starts in degraded mode), a key it accepts without effect, a pin this daemon cannot judge, and a config that is not readable YAML. A project without `daemon.expected_version` is not judged.

```yaml
handlers:
  pre_tool_use:
    expected_version_commit_gate:
      enabled: true
      priority: 48
```

---

#### remote_docs_routing

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `remote_docs_routing` |
| **Priority**   | 37                    |
| **Type**       | Blocking              |
| **Event**      | PreToolUse            |

Routes work to the vendored copy of a page instead of re-fetching it, and warns when that copy has gone stale. Wholly inert until the remote-docs tree exists.

**`WebFetch`** — a URL that is already vendored **and still fresh** is denied, naming the local path and the refresh command. A vendored copy that has gone **stale** is never blocked: there the fetch is effectively the refresh. An unvendored URL is always allowed.

**The capture nudge is scoped to declared domains.** An unvendored URL only draws a "capture this" hint when its host is listed in `documentation.remote.known_sources` — the same map that pre-fills licences, reused so there is one list rather than two that drift. Everything else (a GitHub issue, a status page, a blog post) is left silent, because an advisory that is usually wrong is one people learn to ignore. The host match is exact, never a suffix. Declaring no domains turns nudging off without disabling routing.

**`Read`** — a vendored document past its `stale_after` is allowed with an advisory naming when it was captured and how to refresh it, so the warning arrives with the content. An `unreviewed` licence is named in that same advisory, and fires even when the document is fresh.

URL matching normalises both sides: host case, trailing slash, fragment, known tracking parameters, query order and default ports.

```yaml
handlers:
  pre_tool_use:
    remote_docs_routing:
      enabled: true
      priority: 37
```

---

#### validate_instruction_content

| Property       | Value                          |
| -------------- | ------------------------------ |
| **Config key** | `validate_instruction_content` |
| **Priority**   | 50                             |
| **Type**       | Blocking                       |
| **Event**      | PreToolUse                     |

**Description:** Validates content written to CLAUDE.md and README.md files. Blocks ephemeral content like implementation logs, status indicators, timestamps, and LLM summaries that should not be committed to permanent instruction files.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    validate_instruction_content:
      enabled: true
      priority: 50
```

---

#### web_search_year

| Property       | Value             |
| -------------- | ----------------- |
| **Config key** | `web_search_year` |
| **Priority**   | 55                |
| **Type**       | Advisory          |
| **Event**      | PreToolUse        |

**Description:** Validates that WebSearch tool queries use the current year instead of outdated years. Claude's training data has a knowledge cutoff, so it may default to searching for older years. This handler detects old years in queries and suggests using the current year.

**Example trigger:**

```
WebSearch with query: "React documentation 2024"
(when current year is 2026)
```

**Config example:**

```yaml
handlers:
  pre_tool_use:
    web_search_year:
      enabled: true
      priority: 55
```

---

#### subagent_context_budget

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `subagent_context_budget` |
| **Priority**   | 39                        |
| **Type**       | Blocking (terminal)       |
| **Event**      | PreToolUse (subagents)    |

**Description:** Bounds a subagent's context with a forced handoff, never a kill (Plan 00471 L2). Every tool call re-reads the agent's whole context, so a large agent spends most of its tokens re-reading. It tail-reads the agent's own transcript on each of its tool calls. Past `soft_tokens` it adds context ONCE per band naming the handoff file (`<plan>/subagent-reports/<yymmdd>-<agent>-handoff.md`, else `untracked/scratch/`), a WIP commit and a SendMessage to the lead. Past `hard_tokens` (off by default) it denies every tool except the handoff: Write/Edit/Read under `handoff_globs`, Bash made only of `allowed_bash_prefixes` (quote-aware; no `$(...)`, so a long commit message goes through `git commit -F`), SendMessage and ToolSearch; after three consecutive denials the reason says to stop, the worktree being the handoff (`R-SUBAGENT-CONTEXT-BUDGET`). An agent that cannot Write hands off by SendMessage. A `budget: <N>k` line in a NAMED dispatch's prompt raises that agent's bands, clamped to `max_override_tokens`. A transcript it cannot find or read, one with no usage in its last 4 MiB, and any failure inside the gate ALLOW, with one `unmeasured` verdict per agent and reason in `verdicts.jsonl`. The coordinator is never judged (scope SUB). Companion: `subagent_handoff_gate`.

**Options:**

| Option                  | Default                                                      | Meaning                                                                  |
| ----------------------- | ------------------------------------------------------------ | ------------------------------------------------------------------------ |
| `soft_tokens`           | `300000`                                                     | Context at which the agent is told once to hand off; `null` = off        |
| `hard_tokens`           | `null`                                                       | Context at which only the handoff steps are allowed; `null` = off        |
| `handoff_globs`         | `["**/subagent-reports/**", "untracked/scratch/**"]`         | Where a handoff may be written or read in the hard band                  |
| `allowed_bash_prefixes` | `git status`, `git diff`, `git add`, `git commit`, `git log` | Every Bash segment must start with one in the hard band                  |
| `exempt_agent_types`    | `[]`                                                         | Definition types never measured                                          |
| `max_override_tokens`   | `450000`                                                     | Ceiling for a dispatch's `budget: <N>k` override                         |
| `mode`                  | `additive`                                                   | `additive` extends the built-in globs and prefixes; `replace` swaps them |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    subagent_context_budget:
      enabled: true
      priority: 39
      options:
        soft_tokens: 150000
        hard_tokens: null
        max_override_tokens: 450000
```

---

#### resume_guard

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `resume_guard`      |
| **Priority**   | 39                  |
| **Type**       | Blocking (terminal) |
| **Event**      | PreToolUse          |

**Description:** Guards a SendMessage that would cold-resume a large finished agent (Plan 00471 L3). A message to a stopped agent resumes its whole history, and past the cache TTL that history is re-written to the cache before any work (measured mean: 336k tokens). It resolves `to` to the newest `agent-a<name>-*.jsonl` whose `meta.json` confirms the name, or to the raw agent id, and fires only when the agent is stopped (its last turn ended `end_turn`), cold (idle for `warm_seconds`) and at or above `max_resume_tokens`. `mode: advise` (default) adds context; `mode: deny` refuses (`R-RESUME-COLD-LARGE`). Either way the text names the fresh-spawn route and the agent's handoff or last persisted report when found. A message whose first line starts `RESUME-LARGE: <reason>` is allowed and recorded in the spend ledger. A running agent, a warm resume, a structured message (plan approval, shutdown; it cannot carry the override) and a name this session does not know are never gated. A transcript it cannot measure, or a failure inside the guard, ALLOWS with one `unmeasured` verdict.

**Options:**

| Option              | Default  | Meaning                                                     |
| ------------------- | -------- | ----------------------------------------------------------- |
| `mode`              | `advise` | `advise` or `deny`                                          |
| `max_resume_tokens` | `250000` | Context at or above which a cold resume is judged           |
| `warm_seconds`      | `300`    | The subagent cache TTL; a more recent agent is never judged |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    resume_guard:
      enabled: true
      priority: 39
      options:
        mode: deny
        max_resume_tokens: 150000
```

---

### Advisory Handlers

#### flaggable_work_advisor

| Property       | Value                    |
| -------------- | ------------------------ |
| **Config key** | `flaggable_work_advisor` |
| **Priority**   | 58                       |
| **Type**       | Advisory                 |
| **Event**      | PreToolUse               |

**Description:** Delegate-first advisory for safeguard-flaggable work (Plan 00278 Phase 3). Some caller models carry an API-side content safety classifier that keys on attack-mechanics CONTENT, not intent — reading such material into the main context can silently downgrade the session's model for its whole remainder. When a `Read`/`Edit`/`Write`/`Grep` targets a path matching `flaggable_path_globs`, a `Bash` command mentions such a path, or the tool input text carries 2+ of `flaggable_topic_terms`, it advises (NEVER denies) delegating the whole sub-task to the quarantine subagent BEFORE opening the content — `Agent(subagent_type: "<quarantine_agent>")` — deciding from framing/path never by reading first, taking back only the clean summary. Rate-limited once per session per matched path, so retries pass silently. Ships **disabled**: the flaggable boundary is project-specific.

**Options:**

| Option                  | Default                                        | Description                                                           |
| ----------------------- | ---------------------------------------------- | --------------------------------------------------------------------- |
| `flaggable_path_globs`  | `[]`                                           | Globs of paths whose content is likely to trip the classifier         |
| `flaggable_topic_terms` | `[spoof, spoofing, evasion, exploit, rootkit]` | Topic terms; 2+ distinct hits in the tool input trigger the advisory  |
| `quarantine_agent`      | `hooks-daemon-opus-security`                   | Subagent named in the delegation advice                               |
| `mode`                  | `additive`                                     | `additive` extends the built-in seed lists; `replace` uses only yours |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    flaggable_work_advisor:
      enabled: true
      priority: 58
      options:
        flaggable_path_globs:
          - "firewall/**"
          - "intrusion-detection/**"
        flaggable_topic_terms:
          - tarpit
        quarantine_agent: hooks-daemon-opus-security
        mode: additive
```

---

#### british_english

| Property       | Value             |
| -------------- | ----------------- |
| **Config key** | `british_english` |
| **Priority**   | 60                |
| **Type**       | Advisory          |
| **Event**      | PreToolUse        |

**Description:** Warns about American English spellings in content files (.md, .ejs, .html, .txt). Checks for common American spellings and suggests British equivalents (e.g. `color` to `colour`, `organize` to `organise`). Non-blocking -- allows the operation but adds a warning.

**Checked directories:** the project's configured agent/human documentation
trees (`documentation.trees.agent`/`.human`, default `CLAUDE`/`docs`), plus
the `private_html` extra. The doc-tree names are read from the
`ProjectLayout` facade, so a project configuring non-default tree names is
checked consistently rather than against the hardcoded default.

**Config example:**

```yaml
handlers:
  pre_tool_use:
    british_english:
      enabled: true
      priority: 60
      options:
        extra_check_directories: [private_html] # additive on top of the doc trees
```

---

#### spawn_rate_advisor

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `spawn_rate_advisor` |
| **Priority**   | 60                   |
| **Type**       | Advisory             |
| **Event**      | PreToolUse           |

**Description:** Names the session's load before another agent starts (Plan 00471 L4, L5). On an `Agent`/`Task` dispatch, and on a SendMessage that cold-resumes a stopped agent, it counts the live agents (transcripts that moved within `liveness_seconds` and have not ended their turn, minus those a Stop or SubagentStop reported finished). At `max_concurrent` it names them; at `advise_pct` of the five-hour usage limit (read from the daemon's usage snapshot, which every status-line render fills from `rate_limits`) it says to serialise and gives the reset time. A reading older than `max_age_seconds` is unknown and draws nothing. Never denies. Each fired advisory is a ledger event.

**Options:**

| Option             | Default | Meaning                                                |
| ------------------ | ------- | ------------------------------------------------------ |
| `max_concurrent`   | `null`  | Live-agent count that draws the advisory; `null` = off |
| `advise_pct`       | `80`    | Five-hour limit percentage that draws it; `null` = off |
| `liveness_seconds` | `120`   | How recently a transcript must have moved to count     |
| `max_age_seconds`  | `300`   | Oldest usage reading still trusted                     |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    spawn_rate_advisor:
      enabled: true
      priority: 60
      options:
        max_concurrent: 4
        advise_pct: 70
```

---

#### review_round_advisor

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `review_round_advisor` |
| **Priority**   | 60                     |
| **Type**       | Advisory               |
| **Event**      | PreToolUse             |

**Description:** Counts review rounds per plan or branch (Plan 00471 L9). An `Agent`/`Task` dispatch whose description or prompt says "review" and names a plan (`Plan 00463`) or a work branch (`worktree-...`) is one round for that key; from round `advise_at` it advises comparing this round's findings count with the last and considering an owner decision. A dispatch another handler denied is not counted. Never denies. Ships **disabled**.

**Options:**

| Option      | Default | Meaning                                  |
| ----------- | ------- | ---------------------------------------- |
| `advise_at` | `4`     | The round from which the advice is given |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    review_round_advisor:
      enabled: true
      priority: 60
      options:
        advise_at: 4
```

---

#### subagent_tier_advisor

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `subagent_tier_advisor` |
| **Priority**   | 60                      |
| **Type**       | Advisory                |
| **Event**      | PreToolUse              |

**Description:** Names a cheaper model tier at dispatch time (Plan 00472 T3/T4). On an `Agent`/`Task` dispatch, from the main thread or a subagent, it classifies how the model is chosen (`fork`, `explicit`, `definition`, `env`, `inherited-capped`, `inherited`) and predicts the family. It advises when an inherited or forked dispatch's family is above the type's `ceiling` (else `default_ceiling`; with neither, when it is Opus or above, naming the next tier down), or when an explicit `model` is above the definition's own model. It is silent on a security, adversarial, decide or review role, on a `tier: <reason>` line in the prompt, on an explicit model not above the definition, and when the spawner's model is unknown. The FLOOR advisory fires when a dispatch resolves below the type's `floor` or its role's `role_floors` entry. Each fires once per (session, `subagent_type`, source), counted only when the dispatch went ahead, and is a spend-ledger event. Never denies. See [SUBAGENT_MODEL_TIERS.md](SUBAGENT_MODEL_TIERS.md).

**Options:**

| Option            | Default  | Meaning                                                                         |
| ----------------- | -------- | ------------------------------------------------------------------------------- |
| `mode`            | `advise` | The only value; reserved for a later enforcing mode                             |
| `default_ceiling` | `null`   | Ceiling for a type with no `types` entry; `null` uses the source-based triggers |
| `types`           | `{}`     | `subagent_type` -> `{ceiling, floor}`, each a family                            |
| `role_floors`     | `{}`     | Role (`security`, `adversarial`, `decide`, ...) -> floor family                 |

**Config example (this repository's table):**

```yaml
handlers:
  pre_tool_use:
    subagent_tier_advisor:
      enabled: true
      priority: 60
      options:
        mode: advise
        default_ceiling: sonnet
        types:
          python-developer: {ceiling: sonnet}
          qa-runner: {ceiling: haiku}
          Explore: {ceiling: sonnet}
          code-reviewer: {floor: opus}
        role_floors: {security: opus, adversarial: opus, decide: opus}
```

---

#### workflow_fanout_advisor

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `workflow_fanout_advisor` |
| **Priority**   | 60                        |
| **Type**       | Advisory                  |
| **Event**      | PreToolUse                |

**Description:** Names a `Workflow` script's fan-out before any of its agents start (Plan 00472). A script's `agent()` calls fire no PreToolUse of their own and inherit the session model unless they pass `model`. It reads `tool_input.script` (or an absolute, existing `scriptPath`) without running it, counts each `agent()` site through the literal arrays, `Array.from({length: N})`, counted loops and `args`-driven fan-outs around it (resolving `args` when it is an array), and states the agent count ("at least N" when any site is unknown), the sites with no `model` and the session family they inherit, and whether N is over that family's lifetime `ceilings` entry. An unknown fan-out counts as at the ceiling. Silent when every site passes a model within the ceiling, or when the session model is unknown. On the first call of a session it writes the `tool_input` key names and value types (never a value or the script) to `<untracked>/payload-capture/workflow-shape.json`; a shape it cannot read is allowed with one `unparsed` verdict. Never denies.

**Options:**

| Option     | Default                                        | Meaning                            |
| ---------- | ---------------------------------------------- | ---------------------------------- |
| `ceilings` | `{fable: 10, opus: 25, sonnet: 60, haiku: 60}` | Lifetime agents per session family |

**Config example:**

```yaml
handlers:
  pre_tool_use:
    workflow_fanout_advisor:
      enabled: true
      priority: 60
      options:
        ceilings: {fable: 10, opus: 25, sonnet: 60, haiku: 60}
```

---

## PostToolUse Handlers

These handlers run **after** a tool call completes. They analyse output and provide feedback.

#### command_hints

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `command_hints` |
| **Priority**   | 28              |
| **Type**       | Advisory        |
| **Event**      | PostToolUse     |

**Description:** Generic, config-driven advisory: when a Bash command matches a configured hint's `pattern` — a literal command name matched at the start of a shell segment, recognising path-qualified (`/usr/local/bin/agent-browser`) and `env`-prefixed spellings — a reminder is injected as advisory context. ONE handler, not a handler per hinted command. Ships with a single default hint: running `agent-browser` reminds the agent to close the browser session when finished. Never blocks (`terminal: false`).

The pattern never fires on the configured word appearing as an unrelated argument (`grep agent-browser notes.md`) or inside a commit message — only at the START of a shell segment (after stripping an optional `env `/path prefix), using `utils/shell_segmentation.py` and `utils/command_evasion.py` rather than a hand-rolled match.

Each hint is rate-limited independently via `ttl_seconds`, tracked per `(session_id, hint_id)` in a bounded, in-memory map (state resets on daemon restart — a hint may fire once more than strictly necessary after one). An optional `min_calls_between` adds a secondary count-based gate: even once the TTL has elapsed, at least that many further matching calls must also occur before the hint fires again.

**Config paradigm** (mirrors `idle_housekeeping_advisor`'s `custom_guidance_mode`): `options.mode` is `additive` (default) — the project's `options.hints` list is appended to the built-in set, and a project entry whose `id` matches a built-in one OVERRIDES it — or `replace`, which discards the built-in set entirely and uses only the project's list (possibly zero hints, if none are supplied).

**Hint fields:** `id` (stable identifier, also used for override matching), `pattern` (literal command name), `hint` (the reminder text), `ttl_seconds`, and optional `min_calls_between` (default `0`, disabled).

**Config example:**

```yaml
handlers:
  post_tool_use:
    command_hints:
      enabled: true
      priority: 28
      options:
        mode: additive          # additive (default) | replace
        hints:
          - id: agent-browser-close-session   # overrides the built-in hint of the same id
            pattern: "agent-browser"
            hint: "Custom reminder text"
            ttl_seconds: 1800
            min_calls_between: 0
```

---

#### cleanup_after_merge

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `cleanup_after_merge` |
| **Priority**   | 39                    |
| **Type**       | Advisory              |
| **Event**      | PostToolUse           |

**Description:** After a `git merge` concludes, deletes the branch when it is proven merged and nothing is lost (`branches.cleanup_after_merge.mode: act`, the default), or names the merged branch's delete command (`advise`). `off` silences it. A branch not provably contained in the default branch is never deleted. A worktree holding the branch is never removed here: the line names `git worktree remove <path>`, or, when the worktree holds scratch (`untracked/scratch/`), `hooks-daemon worktree-reap --reap --whole --only <name>` (`--only` may be repeated to name several worktrees), which moves the scratch into the main checkout's `untracked/scratch/ttl-24h/` and then removes the worktree whole. This handler deletes no scratch. Configured by the top-level `branches:` block; see [CONFIGURATION.md](CONFIGURATION.md).

**Config example:**

```yaml
branches:
  cleanup_after_merge:
    mode: act
```

#### ci_state_reading

| Property       | Value              |
| -------------- | ------------------ |
| **Config key** | `ci_state_reading` |
| **Priority**   | 44                 |
| **Type**       | Advisory           |
| **Event**      | PostToolUse        |

**Description:** Tells a GitHub run that is queued from one that is stuck, on a team coordinator seat (Plan 00636 Task 2.3, s5). After `gh run list`, `gh run view --json` or `gh pr checks`, it reads the output already printed (no command or network call of its own) and labels each run that has not started: QUEUED under `stuck_after_minutes`, STUCK at or past it (with the `gh run view` check to make), PENDING where `gh pr checks` folds queued and running together (naming the `gh run list --json` command that can tell), UNKNOWN where the status or creation time cannot be read, or the output was reshaped by `--jq`/`--template`. The block ends with the rule never to assert another seat's code without asking that seat. Silent when nothing is waiting to start. Same seat gate as `owner_directives_register`: a declared worker, no team and a sub-agent are untouched. Never denies, never terminal. The text form of `gh run view` is not read.

| Option                | Default | Description                                             |
| --------------------- | ------- | ------------------------------------------------------- |
| `stuck_after_minutes` | `30`    | A run queued this long reads as STUCK (integer 1..1440) |

**Config example:**

```yaml
handlers:
  post_tool_use:
    ci_state_reading:
      enabled: true   # default
      priority: 44
      options:
        stuck_after_minutes: 30
```

#### branch_touch_recorder

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `branch_touch_recorder` |
| **Priority**   | 40                      |
| **Type**       | Advisory                |
| **Event**      | PostToolUse             |

**Description:** Silently records who created a branch and which branches each session or sub-agent touched (a git command that creates or changes a branch, or a file write inside a branch's worktree). The Stop and SubagentStop guards read this record to judge only the branches the stopping agent touched. Never blocks and prints nothing.

#### evacuation_recorder

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `evacuation_recorder` |
| **Priority**   | 41                    |
| **Type**       | Advisory              |
| **Event**      | PostToolUse           |

**Description:** Records, for the current turn, each Bash command that copies a worktree's or branch's work to an untracked file (`git diff`, `format-patch`, `stash show -p` or `show` by redirect, `tee` or `-o`). `destructive_git` reads the record so that destroying the same worktree or branch later in the same turn is refused (`R-GIT-EVACUATE-THEN-DESTROY`). Never blocks.

#### goal_injection

| Property       | Value            |
| -------------- | ---------------- |
| **Config key** | `goal_injection` |
| **Priority**   | 30               |
| **Type**       | Advisory         |
| **Event**      | PostToolUse      |

**Description:** Plan-execution-start sensor for the ccy PTY supervisor's `/goal` injection (Plan 00269). When a `PLAN.md` Write/Edit under the active plan directory (never `Completed/`) results in `**Status**: In Progress`, the handler renders the configured goal lines, joins them into ONE physical line, and atomically writes a `<session>.goal-intent` signal into the context-sidecar directory. The supervisor (actuator) consumes the signal and types `/goal 🤖 [ccy-supervisor] ...` into the foreground chat, subject to every existing injection rail (idle gate, empty-input-box gate, own-session/foreground scoping, structural validation gate). Opt-in (`default_enabled = False`): a project with no `goal_injection` key at all, including a freshly `init minimal`'d one, does not register it; naming the key, even bare, enables it unless it says `enabled: false`. Never blocks.

The trigger is TRANSITION-based, not state-based (ledger 00466 N3): editing an already-In-Progress plan again in the SAME session does not re-fire, since nothing about the plan's status actually changed. The first edit to an already-In-Progress plan in a NEW session is the one deliberate exception -- it re-establishes the goal after a session restart, through a separate reassert path (no displacement bookkeeping) rather than the full flip path. Manual fallback / debugging tool: `bin/hooks-daemon inject-goal NNNNN` (requires `CLAUDE_CODE_SESSION_ID` in the environment).

**Config paradigm** (mirrors `command_hints`): `options.mode` is `additive` (default) — project `lines` merge onto the built-in set, an entry whose `id` matches a built-in overrides it in place — or `replace`, which uses only the project's lines. The fixed `header` line (machine-origin marker + "NOT human authorisation" clause) is never overridable or removable, even in `replace` mode. Per-line `enabled` flags let a project turn a vetted built-in line on without restating its text.

**Built-in lines:** `header` (always), `work-until-complete` (enabled), `subagents-encouraged` (disabled), `qa-review-subagents` (disabled). The authorisation-flavoured lines ship disabled and their text points at the project's `standing_authorisations` config rather than asserting fresh consent — enabling one is the same deliberate repository-owner act as enabling a standing authorisation entry.

**Placeholders** (closed set; an unknown `{token}` skips the line): `{plan_number}` (5 digits, validated), `{plan_title}` (first PLAN.md heading, sanitised, capped), `{plan_path}` (project-root-relative plan folder).

**Goal ledger (Plan 00276):** every successful emission is also recorded in a daemon-side ledger (`goal-ledger.json` under the daemon untracked dir). Claude Code's `/goal` slot holds ONE condition (last writer wins), so when a new emission lands while another ledgered plan is still `In Progress`, the older entry is marked displaced and the handler injects an advisory naming the displaced plan(s). Entries retire automatically when their plan reaches a terminal status (Complete/Cancelled/Superseded), moves to `Blocked`, or leaves the active plan directory; a goal whose plans are all retired this way is cleared. `Blocked` drops a plan from the goal only: nothing is archived, and the plan-QA terminal-status rules are unchanged. The ledger is fail-open: a missing, corrupt, or unwritable ledger never affects the tool call. `auto_continue_stop` consults the same ledger at Stop time.

| Option                      | Values                 | Default    | Effect                                                          |
| --------------------------- | ---------------------- | ---------- | --------------------------------------------------------------- |
| `mode`                      | `additive` / `replace` | `additive` | Merge project lines onto built-ins, or use only project lines   |
| `lines`                     | list                   | `[]`       | `{id, text, enabled}` entries; matching `id` overrides built-in |
| `once_per_plan_per_session` | `true`/`false`         | `true`     | Latch: fire at most once per `(plan, session)` per daemon run   |

**Config example:**

```yaml
handlers:
  post_tool_use:
    goal_injection:
      enabled: true
      priority: 30
      options:
        mode: additive
        once_per_plan_per_session: true
        lines:
          - id: subagents-encouraged   # enable a vetted built-in line
            enabled: true
          - id: project-motto
            text: "All findings are logged to {plan_path}/REPORTS/."
```

---

#### markdown_table_formatter

| Property       | Value                      |
| -------------- | -------------------------- |
| **Config key** | `markdown_table_formatter` |
| **Priority**   | 31                         |
| **Type**       | Advisory                   |
| **Event**      | PostToolUse                |

**Description:** Formats a `.md`/`.markdown` file in place with `mdformat` + `mdformat-gfm` after `Write`/`Edit`. The WHOLE file is formatted, not just its tables (the same policy as `format-markdown`): table pipes are aligned, and bullet markers, blank lines, escaping and wrapping are normalised too. Ordered lists keep consecutive numbering, `---` thematic breaks are kept, and YAML frontmatter is preserved byte-for-byte. The advisory never claims a narrower change than the one made: it names the known transformations when they account for the whole diff, and otherwise says `Reformatted the whole file (mdformat): ...`. Never blocks.

**Never reformatted:** anything under a plan's `JOURNAL/`; a file holding merge-conflict markers (the markers are named instead); a path matched by `exclude_paths`; and a file in a nested separate git checkout (a directory below the project root with its own `.git`, such as a vendored clone or a submodule). A linked worktree of this repository is still formatted.

**Kept byte for byte:** another tool's generated block, from a lone HTML-comment line naming `begin`/`start` (`<!-- BEGIN_TF_DOCS -->`, `<!-- x:begin -->`) to the next naming `end`, or from `<!-- name -->` to `<!-- /name -->`; markers inside a code fence protect nothing. The CLAUDE.md injector formats only its own `<hooksdaemon>` block.

| Option          | Values    | Default | Effect                                                                                      |
| --------------- | --------- | ------- | ------------------------------------------------------------------------------------------- |
| `exclude_paths` | glob list | none    | Exempt paths from formatting entirely; unions with the project-wide `daemon.exclude_paths`. |

**Config example:**

```yaml
handlers:
  post_tool_use:
    markdown_table_formatter:
      enabled: true
      priority: 31
      options:
        exclude_paths:
          - "docs/generated/**"
```

---

#### validate_eslint_on_write

| Property       | Value                      |
| -------------- | -------------------------- |
| **Config key** | `validate_eslint_on_write` |
| **Priority**   | 10                         |
| **Type**       | Advisory                   |
| **Event**      | PostToolUse                |

**Description:** Runs ESLint validation on TypeScript/TSX files after they are written. Automatically checks for lint errors after file writes and reports issues. Skips files under the canonical vendored/build-directory core (`node_modules`, `vendor`, `third_party`, `dist`, `build`, `.build`, `target`, `.next`, `.venv`, `venv`, `coverage`) plus `test-results`, matched by slash-bounded path containment (Plan 00288) so a first-party path like `src/builder/x.ts` is never wrongly skipped.

**Checked extensions:** `.ts`, `.tsx`

**Cannot-decide results warn, they do not block**: ESLint errors that were actually reported DENY (`R-ESLINT-ERRORS`). If ESLint does not finish within its timeout (`R-ESLINT-TIMEOUT`) or cannot be launched (`R-ESLINT-RUN-FAILURE`), the write is ALLOWED with an advisory saying the file was NOT linted, and one `UNKNOWN-VERDICT` log line is written. Both rule IDs are advisory-only. Silence is not a clean file.

**Bash-authored files**: a `.ts`/`.tsx` file written by a Bash command is checked too, not only one written with `Write`/`Edit`. Only AUTHORING routes count — a `>`, `>>`, `>|` or `&>` redirect, `tee`, or a `cat <<EOF` heredoc. A file the command merely RELOCATES (`cp`, `mv`, `install`, `dd`) is never checked, because those bytes were already on disk and denying the copy would report a defect the command did not introduce. A predicted target that does not exist on disk is skipped.

| Option              | Values         | Default | Effect                                                                                                     |
| ------------------- | -------------- | ------- | ---------------------------------------------------------------------------------------------------------- |
| `check_bash_writes` | `true`/`false` | `true`  | Check `.ts`/`.tsx` files authored by a Bash command. `false` restricts the handler to `Write`/`Edit` only. |

**Config example:**

```yaml
handlers:
  post_tool_use:
    validate_eslint_on_write:
      enabled: true
      priority: 10
      options:
        check_bash_writes: true   # false = Write/Edit only
```

---

#### lint_on_edit

| Property       | Value          |
| -------------- | -------------- |
| **Config key** | `lint_on_edit` |
| **Priority**   | 25             |
| **Type**       | Blocking       |
| **Event**      | PostToolUse    |

**Description:** Runs a language-aware lint check on source files after they are written, and DENIES on failure. Each language runs a cheap syntax check first (`python -m py_compile`, `bash -n`, `go vet`, `php -l`, …) then an optional deeper linter (`ruff`, `shellcheck`, `golangci-lint`, `rubocop`, …). Tools resolve from the daemon's venv before `PATH`. A linter that is not installed ALLOWs with an advisory — that message means the check was skipped, not that it passed (the optional workflow linter, below, is silent instead). Findings of `shellcheck` at the levels `info` and `style` are shown and refuse nothing, unless the project sets its own command in `command_overrides`. `.ts`/`.tsx` files are handled by `validate_eslint_on_write` instead, which is stricter.

**Bash-authored files**: as for `validate_eslint_on_write` above — authoring routes are linted, relocation routes are not. A command that authors several files (`tee a.py b.py`) has each linted, and the first failure is reported.

**Ansible YAML** (Plan 00268): a `.yml`/`.yaml` file is linted when it is
plausibly a playbook or role task file — by Ansible's own path conventions
(`playbooks/`, `roles/`, `tasks/`, `handlers/`, `site.yml`, `play-*`,
`playbook-*`) or by carrying a top-level `- hosts:` / `- import_playbook:`
line wherever it sits. A file directly in `.github/workflows/` goes to the
workflow linter below; everything else sharing the extension is not linted
(`docker-compose*`, `group_vars/`, `host_vars/`, inventories, vault files —
never read). The cheap tier is
`ansible-playbook --syntax-check`, which catches a play that will not LOAD
(e.g. an unbalanced quote inside a `shell:` block); full `ansible-lint` runs
at the `extended` tier. The linter runs from the nearest directory containing
`ansible.cfg`, because roles and collections resolve relative to it.

**GitHub workflows** (Plan 00621): a file directly in `.github/workflows/` is
run through the optional `actions-qa check --file` linter (the
[actions-qa-ci](https://github.com/LongTermSupport/actions-qa-ci/releases)
project). Only its findings exit (1) DENIES; any other exit ALLOWs with a "NOT
checked" advisory, and a missing linter is silent (`workflow_linter_advisor`
suggests it at session start). Budget: `options.timeouts."GitHub Workflow"`.

**Rust** (GitHub #76): `rustc` runs from the nearest `Cargo.toml` with that
crate's edition (`package.edition`, or `[workspace.package].edition` when the
package inherits it, or `2015` when none is set); a file with no `Cargo.toml`
keeps edition 2021. Each file is still compiled on its own, so an error that only
means it cannot be resolved outside its crate (`E0432`, `E0433`, `E0463`,
`E0583`) is not a finding: the write is ALLOWED with an advisory that it was not
checked. Syntax errors and other compiler errors still DENY. A `command_overrides`
template may use `{edition}` as a whole argument; one without it is run as written.

| Option              | Values         | Default | Effect                                                                                            |
| ------------------- | -------------- | ------- | ------------------------------------------------------------------------------------------------- |
| `lint_bash_writes`  | `true`/`false` | `true`  | Lint files authored by a Bash command. `false` restricts the handler to `Write`/`Edit` only.      |
| `languages`         | list           | all     | Restrict which languages are checked.                                                             |
| `command_overrides` | map            | none    | Replace a language's `default`/`extended` command; `extended: null` runs only the syntax check.   |
| `exclude_paths`     | glob list      | none    | Exempt paths entirely; unions with `daemon.exclude_paths`.                                        |
| `timeouts`          | map            | 15s     | Per-language budget in seconds (e.g. `"GitHub Workflow": 30`); a timeout ALLOWs with an advisory. |

**Config example:**

```yaml
handlers:
  post_tool_use:
    lint_on_edit:
      enabled: true
      priority: 25
      options:
        lint_bash_writes: true   # false = Write/Edit only
```

---

#### budget_exhaustion_detector

| Property       | Value                        |
| -------------- | ---------------------------- |
| **Config key** | `budget_exhaustion_detector` |
| **Type**       | Advisory                     |
| **Event**      | PostToolUse                  |

**Description:** Matches a completed tool call's response against a small set of CHANNEL-SCOPED signals — never a keyword scanned across every tool's response — and tells the agent to report a hit to you prominently instead of retrying the exhausted tool or quietly degrading to a worse alternative. These budgets are otherwise invisible: the harness replaces the tool result with a system message, so an agent (or a dispatched sub-agent) can lose a capability mid-task and you never learn why. Advisory only — it never blocks.

Two built-in signals, each matched ONLY against the tool it can genuinely arrive from:

- **WebSearch** — the web-search budget-refusal text ("Web search was not performed" / "web search budget"), only when `tool_name == WebSearch`. Never keys on the ceiling NUMBER (e.g. `CLAUDE_CODE_MAX_WEB_SEARCHES_PER_SESSION`), which would false-fire on ordinary counts.
- **Task/Agent** — a dispatched sub-agent cut off mid-task by a harness usage-limit rejection ("Agent terminated early due to an API error: You've hit your session/weekly limit..."), anchored at the START of the response so a sub-agent's own prose merely quoting the phrase mid-response cannot match. The advisory names which dispatch died (preferring `name`) and tells you to re-brief it once the limit resets. **Foreground dispatches only**: a background/teammate dispatch returns before any later limit hits, so its death never reaches this PostToolUse handler — see Plan 00470 Tasks 3.1/3.2 (StopFailure/Notification) for that separate channel.

A prior "generic" keyword family (any "budget"/"quota"/"limit reached" wording, matched against any non-excluded tool) was removed: it had no confirmed channel and was a repeat false-positive source. Bash is excluded outright — its response is the model's own invoked command output, never a harness-populated field, so no command's stdout is ever scanned regardless of which verb produced it. Each hit is appended to an untracked `budget-exhaustion-events.jsonl` ledger.

**Two structural guards** stop it feeding on its own material: any span of a tool response that structurally IS this handler's own ledger record (a JSON object carrying its record key set) is stripped before matching, and a tool RESPONSE containing a literal marker naming the handler or its ledger is skipped (reading a changelog entry that describes the detector is documentation, not a live signal). Prose that discusses budget exhaustion without naming the detector or matching a signal's own channel/shape is not matched, by design.

| Option           | Values     | Default                                                         | Effect                                                                                                                                                                                                                                                         |
| ---------------- | ---------- | --------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `excluded_tools` | list       | `Read`, `Grep`, `Glob`, `Edit`, `Write`, `NotebookEdit`, `Bash` | Tools whose responses are never scanned. Task/Agent are NOT excluded by default — see the description above.                                                                                                                                                   |
| `extra_patterns` | regex list | none                                                            | Additional project-specific shapes, applied tool-agnostically to any tool not in `excluded_tools`. Pointing one at Bash requires removing `Bash` from `excluded_tools` and writing a pattern specific enough that ordinary output cannot match it by accident. |
| `exclude_paths`  | glob list  | none                                                            | Exempt paths entirely; unions with `daemon.exclude_paths`.                                                                                                                                                                                                     |

**Config example:**

```yaml
handlers:
  post_tool_use:
    budget_exhaustion_detector:
      enabled: true
      options:
        extra_patterns:
          - "custom budget ceiling hit"
```

---

#### operator_signal_notice

| Property       | Value                    |
| -------------- | ------------------------ |
| **Config key** | `operator_signal_notice` |
| **Priority**   | 38                       |
| **Type**       | Advisory                 |
| **Event**      | PostToolUse              |

**Description:** `hooks-daemon signal` writes a per-session `.operator-signal` file warning that the host will reboot or shut down, or that a warned reboot is cancelled. The ccy supervisor types that warning into the session only when it is idle with an empty input box, so an agent in a long turn hears it late, possibly after the stated minutes have run out. This handler adds the same rendered text as hook context at the next tool call, once per signal (session, `ts`, kind) in each agent thread: the main thread and every sub-agent (identified by `agent_id`, since sub-agent events carry the parent's session id) are each told once. It reads one known path per event, ignores a malformed, expired, unknown-kind or other-session file (logging the reason once), and never deletes or rewrites the file: the supervisor's idle-time injection is unchanged and remains its only consumer. Advisory only — it never blocks.

**Config example:**

```yaml
handlers:
  post_tool_use:
    operator_signal_notice:
      enabled: true
      priority: 38
```

---

#### agent_terminated_early_failure_detector

| Property       | Value                                     |
| -------------- | ----------------------------------------- |
| **Config key** | `agent_terminated_early_failure_detector` |
| **Type**       | Advisory                                  |
| **Event**      | PostToolUseFailure                        |

**Description:** The PostToolUseFailure sibling of `budget_exhaustion_detector`'s Agent/Task signal. A foreground Agent/Task dispatch that dies with `is_error: true` delivers its death through PostToolUseFailure's `error` field, not PostToolUse — `budget_exhaustion_detector` never receives this event. Matches the harness's own `Agent terminated early due to an API error: You've hit your session/weekly limit...` text — the live `error` field carries it BARE, with no `Error: ` prefix; that prefix belongs only to the transcript's own separate recording of the same occurrence, and is matched too, optionally — anchored at the response's start with the same stable `(error type rate_limit, HTTP 429` tail requirement as its sibling, channel-scoped to Task/Agent only. The advisory names which dispatch died (preferring `name`) and tells you to re-brief it once the limit resets. **Foreground dispatches only** — a background/teammate dispatch killed after moving to the background never reaches PostToolUse or PostToolUseFailure at all; see Plan 00470 Tasks 3.1/3.2 (StopFailure/Notification) for that channel. Never blocks.

**Config example:**

```yaml
handlers:
  post_tool_use_failure:
    agent_terminated_early_failure_detector:
      enabled: true
      priority: 10
```

---

#### model_downgrade_recorder

| Property       | Value                      |
| -------------- | -------------------------- |
| **Config key** | `model_downgrade_recorder` |
| **Priority**   | 33                         |
| **Type**       | Sensor (silent)            |
| **Event**      | PostToolUse                |

**Description:** When Anthropic's safety classifier substitutes your session's model (typically `fable` → `opus`), Claude Code records the substitution in the session transcript. This handler copies that record to `<daemon untracked dir>/context-sidecar/<session>.model-downgrade`, where the ccy supervisor reads it.

**Why it exists:** the supervisor's model auto-restore has to tell a MACHINE downgrade from a model you chose yourself. Everything else it could look at — typed keystrokes, a model high-water mark, `~/.claude/settings.json` — can only infer that a change *was not* yours, and a live dogfood showed what that costs: the supervisor typed `/model fable` at a human who had just picked Opus, forced their effort to that model's floor, and queued a `/compact`. The transcript record attributes the downgrade to the platform POSITIVELY, so a model you pick yourself is never overridden — it produces no such record.

**Turning it off disables the auto-restore.** Since the supervisor arms only on this signal, a session with no recorder never restores. That is the safe direction, and it is not silent: the supervisor writes `downgrade fable -> opus is unattributed (no fresh, unspent model_downgrade_recorder record) — no restore` to its decision log.

**Effort is not this signal's business at all (Plan 00466 N47).** The supervisor holds no effort opinion and injects no `/effort` command of any kind. Claude Code SAVES a level typed after `/effort` (`low` to `xhigh`; `max` applies to the session only) into your own `settings.json`, so any level the supervisor typed would overwrite your own saved choice — the same fight this signal's restore mechanism exists to avoid for MODEL choice. Effort is per-model `modelSettings` data you configure yourself; see `CLAUDE/development/CcySupervisor.md`.

**A record explains only a nearby drop, once.** The supervisor spends a record by its identity (`record_id`: the transcript entry's `uuid`, or its line's byte offset) once the episode it opened has recovered, and attributes a drop only when the downgrade the record describes happened within five minutes of the drop being seen. The recorder republishes the same record for the rest of the session, so without both a later pick of the fallback model you made yourself would match it again.

It never blocks, never advises, and writes nothing at all for a session that was never downgraded. The signal names both models, both families, the refusal category and the scope — never any message content.

| Option       | Values | Default   | Effect                                                                                              |
| ------------ | ------ | --------- | --------------------------------------------------------------------------------------------------- |
| `tail_bytes` | int    | `1048576` | Bounded transcript tail scanned per tool call (never the whole file, which reaches hundreds of MB). |

**Config example:**

```yaml
handlers:
  post_tool_use:
    model_downgrade_recorder:
      enabled: true
      options:
        tail_bytes: 1048576
```

---

#### dispatch_model_recorder

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `dispatch_model_recorder` |
| **Priority**   | 33                        |
| **Type**       | Sensor                    |
| **Event**      | PostToolUse               |

**Description:** Joins the model an `Agent`/`Task` dispatch actually started on to its tier row (Plan 00472 T1). `agent_dispatch_recorder` writes each dispatch's PreToolUse row (source, predicted family, role, any `tier:` reason) into the spend ledger, keyed by `tool_use_id`; this handler merges `tool_response.resolvedModel`, `modelsUsed` and `agentId` onto it. A result with no PreToolUse row is kept and counted as unjoined. `hooks-daemon tiers` reads the rows. Silent; never blocks.

**Config example:**

```yaml
handlers:
  post_tool_use:
    dispatch_model_recorder:
      enabled: true
      priority: 33
```

---

#### branch_reject_agent_binder

| Property       | Value                        |
| -------------- | ---------------------------- |
| **Config key** | `branch_reject_agent_binder` |
| **Priority**   | 33                           |
| **Type**       | Sensor                       |
| **Event**      | PostToolUse                  |

**Description:** Fills the agent id of a branch-reject reviewer dispatch record from the `Agent` call's `tool_response.agentId` (Plan 00620). It binds only a record that is still unbound and whose session and `tool_use_id` match the call. Silent; never blocks. A failure leaves the record unbound, and disabling the handler has the same effect: an unbound dispatch chains no verdict, so it fails closed.

**Config example:**

```yaml
handlers:
  post_tool_use:
    branch_reject_agent_binder:
      enabled: true
      priority: 33
```

---

## SessionStart Handlers

These handlers run when a new Claude Code session begins. They provide environment information and configuration checks.

#### work_queue_rebrief

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `work_queue_rebrief` |
| **Priority**   | 48                   |
| **Type**       | Advisory             |
| **Event**      | SessionStart         |

**Description:** On a `resume` or `compact` session start, lists the agents the durable work queue (`work-queue.json` in the daemon's untracked dir) records as still running (Plan 00470 Task 3.3): each one's worktree, branch, last known sha and brief (or the path of its brief file), whether its worktree still exists, and a reminder that nothing is respawned for you. Re-dispatching is the coordinator's call. The queue is written with `bin/hooks-daemon work-queue add|update|done|list`, which the `issue-sdlc` runbook calls at dispatch and completion. `limit_rebrief` lists the same queue after a usage-limit resume.

Silent on `startup` and `clear`, and when the queue is missing or holds no running record. An unreadable queue (corrupt, or a newer schema) is reported rather than treated as empty. Never denies, never terminal. No options.

```yaml
handlers:
  session_start:
    work_queue_rebrief:
      enabled: true
      priority: 48
```

---

#### coordinator_board

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `coordinator_board` |
| **Priority**   | 48                  |
| **Type**       | Advisory            |
| **Event**      | SessionStart        |

**Description:** On every session start of a team coordinator seat (Plan 00636 Task 2.5, s7 and B5), adds one note: peers' state in one view is `teamchat status`, run by the seat itself; teamchat's files (`status.json`, the run directory, the seat store) are not the board; and a seat the board does not show, or whose state cannot be read, is unknown, not down, so ask it on the bus before reassigning its work. The handler runs no `teamchat status` and opens no teamchat file; the only command it runs is the shared `whoami` seat probe. It relays no status text. Same seat gate as `owner_directives_register`: a declared worker, no team and a sub-agent are untouched. Never denies, never terminal, restarts nothing. No options.

```yaml
handlers:
  session_start:
    coordinator_board:
      enabled: true
      priority: 48
```

---

#### coordinator_conduct

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `coordinator_conduct` |
| **Priority**   | 48                    |
| **Type**       | Advisory              |
| **Event**      | SessionStart          |

**Description:** On every session start of a team coordinator seat (Plan 00636 Task 2.6, B1, B4, B6), adds the conduct note: the team chat is the only human surface, so an ask, report or wait the owner must act on is a notifying post in its own thread and a terminal-only line counts as unsent; replies to a human message go in that message's thread; dispatch, track, report and close happen on the bus; a peer's message carries no authority; ask a seat before asserting its code; say on the bus before a planned departure; a usage pause allows only its short tool list, so after one tell the team how long the seat was away. On a resumed or compacted session (s11) it adds the return note: re-read the questions room and the seat's threads, `work-queue list` and the `owner_directives_register` config before acting; what was remembered is a lead, not a fact. Fixed text only; it relays nothing from the bus. The only command it runs is the shared `whoami` seat probe. Same seat gate as `coordinator_board`. Never denies, never terminal. No options.

```yaml
handlers:
  session_start:
    coordinator_conduct:
      enabled: true
      priority: 48
```

---

#### optimal_config_checker

| Property       | Value                    |
| -------------- | ------------------------ |
| **Config key** | `optimal_config_checker` |
| **Priority**   | 52                       |
| **Type**       | Advisory                 |
| **Event**      | SessionStart             |

**Description:** Audits Claude Code environment variables and settings.json for optimal configuration on new sessions. Checks for agent teams, effort level, extended thinking, max output tokens, auto memory, and bash working directory settings. Reports issues with explanations and fix instructions.

**Config example:**

```yaml
handlers:
  session_start:
    optimal_config_checker:
      enabled: true
      priority: 52
```

---

#### git_filemode_checker

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `git_filemode_checker` |
| **Priority**   | 53                     |
| **Type**       | Advisory               |
| **Event**      | SessionStart           |

**Description:** Warns once per new session when the current repo has `git config core.fileMode=false`. That setting causes git to lose `100755` on hook scripts during checkout/merge/rebase, which is the primary trigger for the broken-hook-bit bug class. The handler emits an advisory `additionalContext` block explaining the impact and the fix (`git config core.fileMode true`). Skipped on session resume, no-ops outside git repos.

**Config example:**

```yaml
handlers:
  session_start:
    git_filemode_checker:
      enabled: true
      priority: 53
```

---

#### pre_push_hook_gap_checker

| Property       | Value                       |
| -------------- | --------------------------- |
| **Config key** | `pre_push_hook_gap_checker` |
| **Priority**   | 53                          |
| **Type**       | Advisory                    |
| **Event**      | SessionStart                |

**Description:** Warns once per new session when `core.hooksPath` points away from the clone's own hooks directory and the `pre-push` there does not run the daemon's landing hook. The daemon never writes into a shared hooks directory, so without this the push-time landing check is silently off. The warning names the directory and the fix: chain the daemon's hook from that `pre-push`, or install it there. Silent when the hook can run, skipped on session resume, never blocks.

**Config example:**

```yaml
handlers:
  session_start:
    pre_push_hook_gap_checker:
      enabled: true
      priority: 53
```

---

#### suggest_status_line

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `suggest_status_line` |
| **Priority**   | 55                    |
| **Type**       | Advisory              |
| **Event**      | SessionStart          |

**Description:** Suggests setting up the daemon-based status line in `.claude/settings.json` if not already configured. Provides example configuration for user reference. Only runs on new sessions, not resumes.

**Config example:**

```yaml
handlers:
  session_start:
    suggest_status_line:
      enabled: true
      priority: 55
```

---

#### version_check

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `version_check` |
| **Priority**   | 55              |
| **Type**       | Advisory        |
| **Event**      | SessionStart    |

**Description:** Checks if the daemon is up-to-date with the latest GitHub release on new sessions. Caches the result (24 hours by default) to avoid excessive git operations. Only runs on new sessions (not resumes).

**Options:**

| Option            | Default | Description                                         |
| ----------------- | ------- | --------------------------------------------------- |
| `cache_ttl_hours` | `24`    | How long a version-check result is reused, in hours |

**Config example:**

```yaml
handlers:
  session_start:
    version_check:
      enabled: true
      priority: 55
      options:
        cache_ttl_hours: 24
```

---

#### contract_staleness

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `contract_staleness` |
| **Priority**   | 60                   |
| **Type**       | Advisory             |
| **Event**      | SessionStart         |

**Description:** Advises a refresh of the vendored Claude Code hooks contract (`contracts/claude-code-hooks/`) when the installed Claude Code version is newer than `META.json`'s `last_audited_claude_code_version`. **The remedy depends on the install (Plan 00322):** in the daemon repo itself the advisory points at the refresh procedure in `docs/guides/HOOK-CONTRACT-REFRESH.md` (raw-fetch-only extraction); in a client install — where the vendored copy lives under the upgrade-overwritten `.claude/hooks-daemon/` and the refresh is upstream maintainer work — it instead says to upgrade the daemon, or report it upstream if already current. An unresolvable install mode falls back to the client message. Runs on new sessions only, caches the `claude --version` probe for 24 hours, and stays silent when the vendored contract is absent or unreadable — the `hook_contract` QA check owns that failure. Advisory by design, never an auto-refresh (Plan 00271 Decision 3).

**Second check (Plan 00486):** in the daemon repository only, the installed Claude Code is also compared with the newest `reviewed_through` version in `CLAUDE/development/claude-code-versions.yaml`. A newer one gets a single advisory per version naming both versions and the `claude-code-changelog-reviewer` agent to run (RELEASING.md Step 1c). The record exists only in the daemon repo, so the check is silent in a client install and wherever the file is absent or has no reviewed version. The once-per-version marker lives in the same cache file as the probed version.

**Config example:**

```yaml
handlers:
  session_start:
    contract_staleness:
      enabled: true
      priority: 60
```

---

#### remote_docs_staleness

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `remote_docs_staleness` |
| **Priority**   | 68                      |
| **Type**       | Advisory                |
| **Event**      | SessionStart            |

**Description:** Reports vendored documents in the remote-docs tree that are past their `stale_after` date, or whose provenance frontmatter no longer parses — an unreadable document is not fresh, it is unknown. Runs on new sessions only, walks the tree directly (it is deliberately outside the docs-QA corpus), and is silent when the tree is absent, so a project that vendors nothing never sees it. The listing is capped with a total, so a large corpus cannot crowd out the session's other advice.

Advisory by design: staleness is a judgement a human may knowingly accept — an upstream that has not changed is not a problem, and a pinned (`stale_after: never`) snapshot is stale on purpose. Missing provenance, by contrast, is a fact and is blocked at write time by `remote_docs_provenance`.

The freshness window comes from `documentation.remote.default_staleness_days` at capture time.

```yaml
handlers:
  session_start:
    remote_docs_staleness:
      enabled: true
      priority: 68
```

---

#### skill_opportunity_detector

| Property       | Value                        |
| -------------- | ---------------------------- |
| **Config key** | `skill_opportunity_detector` |
| **Priority**   | 61                           |
| **Type**       | Advisory                     |
| **Event**      | SessionStart                 |

**Description:** TTL-gated advisory that says when a skill-opportunity scan is due and points at the `bin/hooks-daemon skill-scan` CLI (Plan 00274). The handler itself does file-stat work only — the pipeline (transcript extraction, clustering, redacted digest, report to `untracked/reports/YYYY-MM-DD-skill-opportunities.md`) lives entirely in the CLI, outside every hook path. The report embeds the judging rubric; the agent dispatches an in-session subagent at it and appends the answer under `## Findings` — the CLI never invokes a model. Report-only: a skill is never auto-created. Ships **disabled** — enabling it is the project's explicit opt-in to transcript mining. The CLI works with the handler disabled (a manual run is consent by definition); `enabled` gates only the advisory. Runs on new sessions only; a corrupt or missing state file counts as "scan due"; a recent failed attempt quietens the advisory for a day so an offline box is not nagged every session.

**Options:**

| Option                   | Default  | Description                                                           |
| ------------------------ | -------- | --------------------------------------------------------------------- |
| `check_interval_days`    | `7`      | Advisory cadence floor; never advises more often                      |
| `transcript_window_days` | `14`     | Only transcript files modified inside this window are read            |
| `max_prompts`            | `100`    | Digest cluster cap — bounds judging input regardless of volume        |
| `extra_exclude_patterns` | `[]`     | Additional content-level noise markers, additive to the built-in list |
| `transcript_dir`         | *(none)* | Override of `~/.claude/projects/<slug>` for tests or unusual layouts  |

**Config example:**

```yaml
handlers:
  session_start:
    skill_opportunity_detector:
      enabled: true
      priority: 61
      options:
        check_interval_days: 7
        transcript_window_days: 14
```

---

#### secret_file_hygiene_checker

| Property       | Value                         |
| -------------- | ----------------------------- |
| **Config key** | `secret_file_hygiene_checker` |
| **Priority**   | 62                            |
| **Type**       | Advisory                      |
| **Event**      | SessionStart                  |

**Description:** Session-start half of the on-disk hygiene the `secret-meta` CLI already reports on demand for one path at a time (Plan 00272 Task 6.1). For every configured protected path (the effective `secret_file_guard` globs) that EXISTS on disk, advises — never blocks — when it is not gitignored, is git-tracked, or is group/world-readable. A file whose content is a whole-file Ansible Vault payload is ciphertext that is meant to be committed, so it gets none of that advice, and the advisory stays silent when nothing else is wrong (Plan 00459). Ciphertext that is untracked or gitignored, which is where the old advice left some projects, is told to come back: remove the ignore rule or add `!/<path>` after it, then `git add <path>`. `gitignore_safety_checker` applies the same rule to `.gitignore` lines: when it advises a protected glob, a `!/<path>` negation follows it for every existing encrypted file it would catch, and it reports encrypted files a present rule already ignores. A YAML file with inline `!vault` values gets a conditional statement in place of the untrack advice. Files are found with `git ls-files` and judged with `stat()` plus that one format check, which runs inside the daemon and returns only a format name, so content never reaches the advisory. A path the config names that is ABSENT is reported too, once, naming the guard it leaves inert (Plan 00414): `sensitive_content`'s `secret_word_list_path` option, or a path-shaped literal in `secret_file_guard`'s `protected_paths`, with that handler enabled. A default nobody configured is not reported. It repeats only when the config or the file's presence changes.

**Options:** none.

**Config example:**

```yaml
handlers:
  session_start:
    secret_file_hygiene_checker:
      enabled: true
      priority: 62
```

---

#### model_fallback_detector

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `model_fallback_detector` |
| **Priority**   | 63                        |
| **Type**       | Advisory                  |
| **Event**      | SessionStart              |

**Description:** Loud alert when the session transcript records a safety-triggered model fallback (Plan 00278 Phase 3/3b). Scans the transcript JSONL for the platform's own `subtype: "model_refusal_fallback"` record (with assistant-message `content[].type == "fallback"` blocks as corroboration) and injects a PROTECTION-DEGRADED-style advisory naming the original model, the fallback model and the refusal category: the substitution is `scope: session`, so the session will not recover on its own — a restart is the only cure. Also writes a secret-redacted diagnostic snapshot (the fallback record plus a bounded window of preceding transcript records) so the project can diagnose WHY it was flagged and tune its `flaggable_work_advisor` delegation config. Advises once per session per distinct fallback record; malformed transcript lines are skipped fail-silent; snapshot write failures degrade to a mention in the advisory.

**Options:**

| Option                    | Default             | Description                                                    |
| ------------------------- | ------------------- | -------------------------------------------------------------- |
| `snapshot_enabled`        | `true`              | Write a diagnostic snapshot per newly detected fallback record |
| `snapshot_dir`            | `untracked/reports` | Snapshot destination, resolved against the project root        |
| `snapshot_window_records` | `20`                | Preceding transcript records captured into each snapshot       |

**Config example:**

```yaml
handlers:
  session_start:
    model_fallback_detector:
      enabled: true
      priority: 63
      options:
        snapshot_enabled: true
        snapshot_dir: untracked/reports
        snapshot_window_records: 20
```

---

#### branch_sweep

| Property       | Value          |
| -------------- | -------------- |
| **Config key** | `branch_sweep` |
| **Priority**   | 56             |
| **Type**       | Advisory       |
| **Event**      | SessionStart   |

**Description:** Prints a short summary of the branches that need attention at session start: commits contained nowhere, merged but undeleted, dormant (advisory and noisy stages), and open work against `branches.wip.cap`. The full report is `bin/hooks-daemon branch-sweep`. Never blocks. Thresholds come from the top-level `branches:` block; see [CONFIGURATION.md](CONFIGURATION.md).

#### scratch_sweep

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `scratch_sweep` |
| **Priority**   | 56              |
| **Type**       | Advisory        |
| **Event**      | SessionStart    |

**Description:** Creates this session's scratch directory, `untracked/scratch/ttl-24h/<unix>-s-<YYYYMMDD>-<session id>/`, in the checkout the session starts in, with a daemon-written `.scratch-session.json` manifest (session id, birth, checkout, branch, entries), and announces it as "your scratch directory" with the `bin/hooks-daemon scratch new` command. Idempotent per session id and runs on every source, since compaction drops the earlier announcement. A failure to create it is one advisory line; it never blocks.

#### plan_qa_sweep

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `plan_qa_sweep` |
| **Priority**   | 57              |
| **Type**       | Advisory        |
| **Event**      | SessionStart    |

**Description:** At the start of each new session, sweeps the whole plan directory with the plan QA check catalogue and injects ONE compact drift report as advisory context. Silent when the tree is clean; skipped on session resume.

The catalogue has two halves. The **cross-file** checks compare documents against each other and against git (index/folder bijection, number collisions, statistics recount, index row length, archive structure, status-vs-location coherence, staleness and dormancy). The **document-level** checks apply single-document rules to every `PLAN.md` already on disk: `status-line-present`, `status-enum-and-date`, `header-body-coherence`, `task-grammar`, `path-existence` and `journal-dayfile-naming`.

That second half exists because a rule enforced only at write time cannot see what predates it — a violation introduced before the rule shipped, or by a `git mv`, a merge, or any path other than a Write/Edit tool call, would otherwise never be examined again. The rules that stay edit-only are the ones about the *act of writing* rather than about on-disk state (`archive-immutability`, `journal-append-only`, `journal-dayfile-is-today`, `plan-doc-size`, `template-metadata`), plus `terminal-placement-hint`, whose condition `location-status-coherence` already reports at sweep. Each records its reason in `src/claude_code_hooks_daemon/plan_qa/checks/common.py`, and a test enforces that the classification stays total.

`path-existence` is scoped to plans whose work has begun: a `Not Started`, `Blocked` or `Dormant` plan names the files it *intends* to create, so a missing path there is the expected state rather than drift.

`plan-link-resolves` is sweep-only and advise-only. It reports a live `PLAN.md` linking to a plan that has since been archived — naming the repointed path — and a link whose target exists nowhere. A link is resolved by plan NUMBER across the active root and every archive directory, so an archived plan is found rather than reported dead. Archived plans and journals are exempt: a record is not rewritten to match today's tree, and a journal is append-only. It is not registered at edit or commit time because docs QA's `pointer-resolves` already blocks a link that is new in that edit or commit.

`archival-links-resolve` is the one exception to that exemption, and it runs only in the commit gate. Archiving a plan moves it one directory deeper, so its relative links all shift by a level, and the archival commit is the one commit still writing the record. For each `.md` file the commit renames into an archive directory (journals excluded, because they are append-only), a link that resolved before the move and does not after BLOCKS with the repoint that restores it. A link already dead before the move is advised, not blocked.

**Fires when:** a new (non-resumed) session starts with `plan_workflow.qa.enabled` true and `sweep_mode: advise`. A configured plan directory that does not exist is itself reported as a structural finding. Findings about a plan path matching the project-wide `daemon.exclude_paths` are dropped from the report (see [Path Exclusion](#path-exclusion-exclude_paths)).

**Enforcement mode:** honours `plan_workflow.qa.sweep_mode` (`advise` | `off`, default `advise`). The sweep never blocks -- it only reports drift for you to fix as plan housekeeping.

**Policy configuration:** shares the top-level `plan_workflow.qa` block documented under [`plan_qa_edit`](#plan_qa_edit) -- the archive dir names, `staleness_days`, and the legacy/collision allowlists all apply to the sweep.

**CLI:** the same catalogue runs against the HEAD tree with `.claude/hooks-daemon/bin/hooks-daemon plan-qa --sweep`, which exits 1 only while a block-level finding remains (advise-only exits 0; CI-able). Single-file lint is `plan-qa --lint <PLAN.md>` and the staged-commit check is `plan-qa --check-staged`; add `--json` to any of these for machine-readable output.

`--lint` accepts a relative or absolute path — a relative one resolves against the current directory — and it never reports "clean" for a file it did not examine: a target outside the plan tree exits 2 naming the directory it expected, and a clean single-file run names the file it read rather than claiming the whole tree is clean.

**Config example:**

```yaml
handlers:
  session_start:
    plan_qa_sweep:
      enabled: true
      priority: 57
```

---

#### docs_qa_sweep

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `docs_qa_sweep` |
| **Priority**   | 64              |
| **Type**       | Advisory        |
| **Event**      | SessionStart    |

**Description:** At the start of each new session, rebuilds the doc corpus index (link graph over the two audience trees, `.claude/rules`, `.claude/skills`, `.claude/agents`, and root-level `.md` files) and checks it with the docs QA SWEEP-stage catalogue, injecting a compact drift report as advisory context. Never blocks; silent when the corpus is clean.

**Checks:** `pointer-resolves` (dead links), `generated-doc-hand-edit` (a generated doc that looks hand-edited or stale against the daemon's own version), `rules-file-shape` (a `.claude/rules/*.md` file violating the pointer-only contract), `quote-drift` (re-verified fresh from disk every sweep — the backstop for the advisory-only `quote-source-stale` check, which only fires at edit time), `at-import-census` (an `@path.md` import outside the resident allowlist, found anywhere in the corpus), `module-doc-budget` (every sub-folder `CLAUDE.md` re-measured against its line budget — SWEEP has no before/after to judge worse-only against, so a block-eligible-at-EDIT finding is always reported here as advisory), `duplicate-block` (a structured block — fenced code, table, or list run of 3+ items — whose normalised content matches one in a DIFFERENT document; always advisory, with no block path at all), and `source-tree-markdown` (Plan 00288: a `.md` file under a declared `layout.source_dirs`/`test_dirs` entry that is not a `CLAUDE.md`, `README.md`, generated-docs entry, or test-fixture file — SWEEP-only by design so it never double-reports with `markdown_organization`'s write-time location gate; silent when no `layout:` source/test dirs are declared).

The injected report is capped at the first 8 findings, with a trailing `...and N more` line naming the CLI for the rest — the CLI report itself is never capped.

**Fires when:** a new (non-resumed) session starts with `documentation.enabled` true and `sweep_mode: advise`. A markdown file matching the project-wide `daemon.exclude_paths` is outside the corpus and the shared markdown walk alike, so no sweep check sees it (see [Path Exclusion](#path-exclusion-exclude_paths)).

**Enforcement mode:** honours `documentation.qa.sweep_mode` (`advise` | `off`, default `advise`).

**Policy configuration:** shares the top-level `documentation` block documented under [`docs_qa_edit`](#docs_qa_edit).

**CLI:** the same catalogue runs against the current tree with `.claude/hooks-daemon/bin/hooks-daemon docs-qa --sweep`, which exits 1 only while a block-level finding remains (advise-only exits 0; CI-able); add `--json` for machine-readable output.

**Config example:**

```yaml
handlers:
  session_start:
    docs_qa_sweep:
      enabled: true
      priority: 64
```

---

#### tool_disable_advisor

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `tool_disable_advisor` |
| **Priority**   | 65                     |
| **Type**       | Advisory               |
| **Event**      | SessionStart           |

**Description:** Plan 00293. When the project declares tools in `tool_policy.never_want`, this advisory checks at session start whether each one's source-level disable is actually present in the project's `.claude/settings.json` — `"enableArtifact": false` for Artifact, a bare tool name in `permissions.deny` for any other tool — and, when it is not, names the exact settings change. It never edits settings itself. When Artifact's disable IS in place but the [`artifact_publish_blocker`](#artifact_publish_blocker) `source_disable` option is off, it names that option so the enforcement lives in one deliberate place.

**Honest limits:** detection reads PROJECT settings only. A disable applied at user level, via env var, or in managed settings is invisible to this scan, so findings are worded as "no source disable found in project settings", never "not disabled". Pairs with `bin/hooks-daemon tool-report`, which recommends disable candidates from transcript usage.

**Opt-in (ships disabled).**

**Config example:**

```yaml
handlers:
  session_start:
    tool_disable_advisor:
      enabled: true   # opt-in; requires tool_policy.never_want declarations to do anything
      priority: 65
```

---

#### monorepo_detector

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `monorepo_detector` |
| **Priority**   | 66                  |
| **Type**       | Advisory            |
| **Event**      | SessionStart        |

**Description:** Plan 00296 Task 3.4. Detection advises, never decides (`CLAUDE/Code/WorkspaceResolution.md`): when manifest files (`package.json`, `composer.json`, `pyproject.toml`, `go.mod`, `Cargo.toml`) are found BELOW the repository root with none AT it, and no `projects:` block is declared, this advisory names the workspaces it found and prints a ready-to-paste `projects:` block for `.claude/hooks-daemon.yaml`. It never resolves a project boundary itself — only a declared `projects:` entry does that.

**Honest limits:** the walk skips vendored/build directories and dotdirs, and does not descend into a directory holding its own `.git` (a different repository, not a sub-project). It is bounded to a few directory levels below the root so a huge repository cannot make session start slow — a workspace nested deeper than that bound goes unreported.

**Silent when:** a manifest exists at the repository root (an ordinary single-project repo), `projects:` is already declared, or no manifest exists anywhere below the root.

**Config example:**

```yaml
handlers:
  session_start:
    monorepo_detector:
      enabled: true
      priority: 66
```

#### lsp_noise_checker

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `lsp_noise_checker` |
| **Priority**   | 69                  |
| **Type**       | Advisory            |
| **Event**      | SessionStart        |

**Description:** Plan 00368. Claude Code injects a language server's diagnostics into the agent's context after every edit, and a stream that carries noise (other checkouts' half-built branches under the daemon's runtime dir, archived plan probes, vendored and build output, the vendored remote-docs tree) trains the agent to skim it, which is the same as having no LSP at all. This is a Strategy Pattern handler (`strategies/lsp_noise/`, see its `CLAUDE.md`) with zero language-specific logic of its own: on a new session, for every supported language present, it asks that language's strategy for two checks and prints the exact fix for each. Every mechanism below is verified against Claude Code's own marketplace plugin configs (`anthropics/claude-plugins-official`'s `.claude-plugin/marketplace.json`, which carries no `settings`/`initializationOptions` for any of these plugins) and each tool's own docs, never assumed:

| Language              | `R-LSP-CONFIG-EXCLUDE` mechanism                                                                                                                                                                                                                                                                                                                                | `R-LSP-SERVER-STALE` process |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------- |
| Python                | `pyrightconfig.json` (or `[tool.pyright]` in `pyproject.toml`) `exclude`                                                                                                                                                                                                                                                                                        | `pyright-langserver`         |
| TypeScript/JavaScript | `tsconfig.json` (or `jsconfig.json`) `exclude`                                                                                                                                                                                                                                                                                                                  | `typescript-language-server` |
| Go                    | No exclude list - gopls scopes to `go.mod`'s module boundary; reported only when a non-project tree holds `.go` files inside it                                                                                                                                                                                                                                 | `gopls`                      |
| Rust                  | No exclude list, but workspace membership is editable - reported entries go into the root `Cargo.toml`'s `[workspace] exclude`                                                                                                                                                                                                                                  | `rust-analyzer`              |
| PHP                   | No project file at all - intelephense takes `files.exclude` only via LSP client settings, which the official `php-lsp` plugin never sets; the fix is a project-scope LSP plugin under `.claude/plugins/*/` that re-registers `.php` with its own `settings` (the first registered server for an extension wins, so this genuinely replaces the marketplace one) | `intelephense`               |

The derived non-project-tree list itself is language-agnostic and shared by every strategy: the daemon's runtime directory (`untracked`), the configured plan directory (`plan_workflow.directory`), the reviewed vendored/build directory names at any depth (`**/node_modules`, `**/vendor`, `**/dist`, `**/build`, `**/.venv`, …) and the remote-docs tree (`documentation.trees.remote`). `R-LSP-SERVER-STALE` names the pid(s) whose start time predates the language's own anchor file (the config file for Python/TypeScript, `go.mod`/`Cargo.toml` for Go/Rust, the override plugin file for PHP) and the command that ends them; the harness respawns a fresh server on the next LSP use.

**Honest limits:** coverage for Python/TypeScript is judged on the entry text (equal, parent directory, or the bare name of an any-depth glob), not by asking the server what it would actually analyse; a config that reaches the same effect through `include` alone is still reported. The Go/Rust walk is scoped to the daemon's plain (non-glob) required trees only - see `go_strategy.py`/`rust_strategy.py` for why. The PHP check verifies only that a qualifying override FILE exists, not that it is enabled in `.claude/settings.json`. The process scan sees this machine's process table only.

**Silent when:** the project has no supported language's root-level toolchain marker, the session is a resume, every derived tree is excluded for every present language, and no matching language-server process predates its check's anchor file.

**Config example:**

```yaml
handlers:
  session_start:
    lsp_noise_checker:
      enabled: true
      priority: 69
```

---

## PreCompact Handlers

These handlers run before Claude Code compacts (summarises) the conversation to save context window space.

#### transcript_archiver — REMOVED

This handler archived the full conversation transcript to a timestamped file before each compaction. It was **removed in Plan 00233**, and the daemon now accepts a leftover `transcript_archiver:` config key without complaint, so an unedited config keeps working.

It was removed because it protected nothing:

- Compaction never deletes the original transcript.
- The original already lives on the same persistent storage as the copies.
- Nothing ever read the archives — no code parsed one.

**Action on upgrade:** delete the `transcript_archiver:` block from your config (optional — it is ignored), and delete `untracked/transcripts/` to reclaim the disk. Those archives are copies of transcripts you still have.

**If you want the transcript:** read Claude Code's own file at `~/.claude/projects/<project-slug>/<session-id>.jsonl`. Note it is **not** redacted.

---

## SessionEnd Handlers

None ship today. `cleanup`, the only one, was removed in Plan 00237: it reaped a `temp/hooks/` directory that nothing in the codebase has ever written. SessionEnd remains a dispatchable event, so a project-level handler can be registered under `session_end` in the usual way.

---

## Stop Handlers

These handlers run when Claude stops generating a response.

#### branch_stop_guard

| Property       | Value               |
| -------------- | ------------------- |
| **Config key** | `branch_stop_guard` |
| **Priority**   | 9                   |
| **Type**       | Blocking            |
| **Event**      | Stop                |

**Description:** Refuses a stop (rule `R-BRANCH-STOP-GUARD`) while a branch this session touched is dirty, holds commits no remote contains, or is merged but not deleted. The message lists the commands that finish, park or hand over each branch. It yields to the usage-pause and release gates and gives way after 3 blocks; stops refused only on a branch the main thread touched in an unlocked `.claude/worktrees/` worktree with no work-queue record have a separate budget of 3, so they never spend the blocks owed to the session's other branches. `branches.stop_guard.mode: warn` only warns. A touched open branch past the dormancy block stage, or in an open pool over `branches.wip.cap` (branches on one tip counted once), refuses the stop only when `dormancy.mode` / `wip.mode` is `block`; `warn` reports it and allows the stop. An over-cap stop is also allowed when every remaining over-cap branch is named (as a whole token) in the headline of an open, waiting human question in the team's teamchat questions room, read with `teamchat questions --waiting` on each stop; this works for the coordinator seat only (any other seat, or no teamchat, gets no exit and the block-count fallback applies), and it never loosens any other finding.

**Config example:**

```yaml
branches:
  stop_guard:
    mode: block
```

#### owner_wait_stop_guard

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `owner_wait_stop_guard` |
| **Priority**   | 3                       |
| **Type**       | Blocking                |
| **Event**      | Stop                    |

**Description:** A coordinator seat that stops waiting on a human must have told them on the team bus. A main-thread stop whose text after `STOPPING BECAUSE:` waits on a human (ordinary wordings count: "blocked on the owner", "pending the user's answer", "need the owner to pick", "until the operator decides"; the target must be an owner, human, user or operator noun, an `@handle`, or a name in `owner_names`, so "waiting for Renovate", "Docker needs to pick up" and "pending CI response" do not count; quoted spans and a negated clause such as "not waiting on any user input" do not), or whose session is in the `awaiting-human` mode, is refused (rule `R-STOP-OWNER-WAIT-UNBUMPED`) unless every open owner-facing thread the seat asked or owns got a NOTIFYING post from this seat, with a real body, within `window_minutes`. A body of only mentions, thread ids, bump words and stopwords (`bump Q61`, `still waiting on @owner`) is not a real body. The `goal-blocked` mode alone is not a wait on a human. The refusal names the threads, the one `teamchat bump --team <team> ...` command and the `pingbus thread ... --ask` forms, never restates the waits. It applies only per team where the role probe says this seat is `coordinator`; a declared worker, no team or a sub-agent reads nothing. An unknown role, an unresolved probe or a stop whose message cannot be read keeps the guard armed: it counts as an unconfirmed wait under `on_unreadable_bus`. Only a stop that re-enters after THIS guard's own refusal is passed (one refusal per stop chain); another handler's deny is judged afresh. Its refusal (the fault refusal too) carries `auto_continue_stop`'s stand-in requirement on an `[awaiting-human]` stop, and `auto_continue_stop` judges the re-stop after this guard's refusal afresh, so its own refusals (QA failure, rhetorical question) are not hidden. Any fault while checking an armed coordinator's stop refuses it once with static text, whatever `on_unreadable_bus` says. It stands aside while the session is usage-paused. Never terminal. Design: [00630 DESIGN.md section 20.1](../../CLAUDE/Plan/00630-coordinator-level-skills-ccy-teams-aware/DESIGN.md).

**Unreadable bus:** with the default `on_unreadable_bus: auto`, a wait the bus cannot confirm is refused once (saying why) where the adapter reports the notify flag and thread relation readable, and otherwise allowed with an advisory naming the team and the thread classes left unchecked. On pingbus v1 the adapter cannot read the notify flag, so `auto` allows with the advisory; that advisory reaches the session as stop context, which costs one extra continue turn per waiting coordinator stop. `refuse` always refuses an unconfirmed wait once (on v1 that is every waiting coordinator stop); `allow` fails open with a WARNING. An invalid value fails closed to `refuse` (not to the default `auto`), with a warning, and so does an adapter whose flag probe raises.

| Option              | Default | Description                                                                                                            |
| ------------------- | ------- | ---------------------------------------------------------------------------------------------------------------------- |
| `window_minutes`    | `30`    | A notifying post older than this does not count (integer 1..1440)                                                      |
| `on_unreadable_bus` | `auto`  | `auto` refuses where the adapter can read the flags, else allows with an advisory; `refuse` always; `allow` fails open |
| `owner_names`       | `[]`    | Team humans' names a stop may wait on ("waiting on Joseph"); an invalid value names nobody                             |

**Config example:**

```yaml
handlers:
  stop:
    owner_wait_stop_guard:
      enabled: true   # default
      priority: 3
      options:
        on_unreadable_bus: auto   # default; refuse | allow
```

---

#### goal_loop_detector

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `goal_loop_detector` |
| **Priority**   | 5                    |
| **Type**       | Advisory (observer)  |
| **Event**      | Stop                 |

**Description:** Watches for a goal loop: a session that keeps stopping with `STOPPING BECAUSE:` while the goal evaluator keeps answering "not met", with no human prompt in between. On each main-thread Stop it reads only the transcript lines added since its last read (a session it has not seen before is read from its last 2 MiB only), counts stop-then-unmet cycles inside the window, and appends to the session-mode transition log: `near-miss` one cycle short of the threshold, `would-enter` at it, and `loop-reset` when a human prompt, a goal met or cleared, or a repository change (the committed tree plus tracked changes, plan journals and `untracked/` excluded, so a journal-only commit is not a change) empties the count. Stop-text similarity is recorded as evidence only. It never blocks a Stop; only `act` mode (the default) enters a mode. An unreadable transcript, a changed or shrunk transcript (re-anchored at its end), a failed git read and a failed log append are each logged as a WARNING and the Stop is allowed. Main thread only; never terminal.

A loop that stays latched (`observe`) or blocked (`act`) logs `loop-persisting` every `persist_every_crossings` further crossings, with its cycles, crossings and first-seen time; the first one also queues one line telling the agent to run `bin/hooks-daemon clear-goal` (it retracts this session's goal only), journal why the goal cannot be satisfied, and stop with the real blocker stated. Act mode's entry notice says the same.

In `act` mode (the default) the detector enters the `goal-blocked` session mode when a loop is detected and clears the goal. With `mode: observe` it only logs. The block ends on a human prompt, the `blocked_hours` timer, a repository change, or `hooks-daemon session-mode unblock` (which refuses a declared `awaiting-human` block). How the block fits the other session modes: [CLAUDE/SessionModes.md](../../CLAUDE/SessionModes.md).

**Backstop without ccy:** Claude Code itself caps consecutive stop-hook continuations at 8. Each tool call resets the count, and `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` raises the cap. After the cap Claude Code pauses the goal until the next message. A loop that makes tool calls between stops never reaches the cap, which is why the detector exists.

**Options:** `mode` accepts `act` (default) or `observe`; any other value is reported at session start and withheld.

| Option                     | Default | Description                                                        |
| -------------------------- | ------- | ------------------------------------------------------------------ |
| `mode`                     | `act`   | `act` enters goal-blocked and clears the goal; `observe` logs only |
| `cycle_threshold`          | `3`     | Cycles in the window that count as a loop (positive integer)       |
| `declared_cycle_threshold` | `2`     | The threshold when every cycle's stop declares `[awaiting-human]`  |
| `window_minutes`           | `30`    | Cycles older than this, measured back from the newest, drop out    |
| `blocked_hours`            | `4`     | Positive number; the goal-blocked TTL in `act` mode                |
| `persist_every_crossings`  | `5`     | A `loop-persisting` record every N further crossings of one loop   |

**Config example:**

```yaml
handlers:
  stop:
    goal_loop_detector:
      enabled: true   # default
      priority: 5
      options:
        cycle_threshold: 3
```

---

#### usage_pause_stop_gate

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `usage_pause_stop_gate` |
| **Priority**   | 6                       |
| **Type**       | Blocking                |
| **Event**      | Stop                    |

**Description:** While a session is usage-paused (see `usage_pause_gate`), a stop is accepted only once `session_crons` holds exactly ONE cron, the usage-resume cron (prompt starting `[tick:usage-resume]`) on the schedule `*/10 * * * *`. Otherwise the pause directive is repeated (`R-USAGE-PAUSE-STOP`). A session that reaches a Stop over its ceiling is paused here too. A stop that re-enters after the block is allowed and logged, so the session is never trapped; an absent `session_crons` allows. While paused, `auto_continue_stop`, `cron_stop_enforcer` and `cron_subagent_stop_enforcer` stand down on the same predicate. Main thread only; never terminal; inert unless a pause is recorded.

**Options:** none.

**Config example:**

```yaml
handlers:
  stop:
    usage_pause_stop_gate:
      enabled: true   # default
      priority: 6
```

---

#### background_task_recorder

| Property       | Value                      |
| -------------- | -------------------------- |
| **Config key** | `background_task_recorder` |
| **Priority**   | 9                          |
| **Type**       | Advisory (sensor)          |
| **Event**      | Stop                       |

**Description:** Records which subagent and teammate tasks a Stop's `background_tasks[]` reports as no longer running, so `spawn_rate_advisor`'s live count drops them, and refreshes the live snapshot the `spend_meter` segment reads (Plan 00471 L4). An absent list is unknown and records nothing. Never blocks.

**Options:** none.

---

#### auto_continue_stop

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `auto_continue_stop` |
| **Priority**   | 15                   |
| **Type**       | Blocking             |
| **Event**      | Stop                 |

**Description:** Enables true auto-continue without user input. Reads the conversation transcript to detect if Claude's last message was a confirmation question ("Would you like me to continue?", "Should I proceed?", etc.) and blocks the stop with an auto-continue instruction. Includes loop prevention via `stop_hook_active` check.

**Goal-ledger Stop defence (Plan 00276):** on the default explain-or-continue denial, the handler consults the daemon-side goal ledger (`goal-ledger.json`, written by `goal_injection`) and appends a challenge naming EVERY ledgered plan still `In Progress` — including plans whose `/goal` condition was displaced by a later goal (the upstream slot is last-writer-wins). Entries retire when their plan reaches a terminal status or is archived, after which stops are no longer challenged on their behalf. Fail-open: a missing or unreadable ledger leaves the default message unchanged.

**Awaiting-human session mode (Plan 00298, declaration token added by Plan 00337, session mode since Plan 00501):** when the explicit-stop-explanation branch ALLOWs a stop declaring that the human is the only thing blocking it, the handler puts the session into the `awaiting-human` session mode in the daemon's session-modes registry, for 24 hours. `failsafe_cron_blockage_suppressor` reads that mode to drop delivered failsafe-cron ticks before they reach the model. Fail-open: a missing `session_id` or a registry that cannot be written leaves the session out of the mode (logged at WARNING) and never affects the Stop decision.

Two routes arm it, and only the first is the supported one:

- **The declaration token** — `STOPPING BECAUSE: [awaiting-human] <reason>`. Matched as a literal immediately after the prefix, so any wording after it works. Anchoring to that position is deliberate: matched anywhere in the text, a stop message merely *discussing* the token would arm suppression on a session that is not blocked, and the symptom would be ticks silently not arriving.
- **The legacy prose patterns** — a short enumerated set of exactly four ("blocked only on human input", "blocked only on the owner's input", "need user input", "waiting only on the user's decision"; the last requires "only", before or after the target, so an incidental "waiting for the owner's decision" does not arm), never a broad "input" substring match. These are a compatibility fallback and are **closed to extension**: a phrasing they miss is handled by the token, not by adding a fifth pattern. Two rounds of widening (Plan 00298 → Plan 00314) each ended in another miss, which is why the mechanism moved to an exact declaration.

**Options:**

| Option               | Type   | Default | Description                                                                                                                                                                                                            |
| -------------------- | ------ | ------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `continue_on_errors` | `bool` | `true`  | When true, auto-continues even when Claude's message contains error patterns ("error:", "failed:"). Prevents sessions blocking until user returns. Set to `false` to restore original behaviour of stopping on errors. |

**Config example:**

```yaml
handlers:
  stop:
    auto_continue_stop:
      enabled: true
      priority: 15
      options:
        continue_on_errors: true  # default: auto-continue on errors too
```

---

### Why `auto_continue_stop` is the only Stop handler

`auto_continue_stop` is **terminal** and its `matches()` returns true for
almost every Stop event. The handler chain stops at the first matching terminal
handler *regardless of the decision it returns*, so an ordinary ALLOW ends the
chain just as completely as a deny. **Any Stop handler you register above
priority 10 will never run on a normal stop.**

This is not theoretical: `hedging_language_detector`, `dismissive_language_detector`
and `task_completion_checker` all shipped under `stop:`, all looked live in the
config, and none of them ever executed. They were removed in v3.53.0.

If you want to audit assistant messages, use the **`nitpick` pseudo-event**
instead — it fires per turn rather than once per session, and nothing shadows
it. See [Pseudo-Events](CONFIGURATION.md). If you genuinely need the Stop event,
register **below** priority 10 and confirm it fires;
`tests/integration/test_stop_chain_terminal_shadowing.py` pins the boundary.

---

## SubagentStop Handlers

These handlers run when a subagent (Task tool agent) completes.

#### branch_subagent_stop_guard

| Property       | Value                        |
| -------------- | ---------------------------- |
| **Config key** | `branch_subagent_stop_guard` |
| **Priority**   | 12                           |
| **Type**       | Blocking                     |
| **Event**      | SubagentStop                 |

**Description:** The sub-agent twin of `branch_stop_guard` (rule `R-BRANCH-SUBAGENT-STOP-GUARD`): refuses a sub-agent stop while a branch that sub-agent touched is dirty, unpushed or merged but undeleted. A written handoff waives the merged-not-deleted finding. `branches.stop_guard.unpushed_subagent` (`block`, `advise`, `off`) sets how unpushed commits are treated; this repository uses `advise` because its sub-agents are told not to push.

#### branch_reject_verdict_recorder

| Property       | Value                            |
| -------------- | -------------------------------- |
| **Config key** | `branch_reject_verdict_recorder` |
| **Priority**   | 13                               |
| **Type**       | Sensor                           |
| **Event**      | SubagentStop                     |

**Description:** Turns the branch-reject reviewer's final, clean stop into a verdict, and writes a keep record when the verdict is keep (Plan 00620). It reads the reviewer's own transcript and `meta.json`, and takes the reply only from `last_assistant_message`. The core then checks that the stop belongs to a requested and dispatched review. One review nonce has at most one verdict. A second stop of the same review, or a stop with `stop_hook_active` set, withdraws the verdict, so a reply that a stop hook blocked never counts. Silent; never blocks. It sits at 13 because no handler may follow the terminal `subagent_report_size_blocker` (15). Disabling it fails closed: no verdict is recorded, so no removal is unlocked.

#### subagent_report_size_blocker

| Property       | Value                          |
| -------------- | ------------------------------ |
| **Config key** | `subagent_report_size_blocker` |
| **Priority**   | 15                             |
| **Type**       | Blocking (terminal)            |
| **Event**      | SubagentStop                   |

**Description:** Denies a SubagentStop whose `last_assistant_message` exceeds a configured character threshold. The vendored SubagentStop contract (v2.1.252) delivers `last_assistant_message` directly on `hook_input`. A live reproduction (Plan 00307) measured a ~24k-token inline report silently truncated in the MIDDLE by the harness while both start/end sentinels survived intact — the coordinator received something that looked complete while roughly seven sections were missing. This handler is the return-time half of the fix; [`dispatch_declaration`](#dispatch_declaration) is the dispatch-time half.

**Fires when:** `last_assistant_message` is a string longer than `threshold_chars`. The deny message instructs the agent to write the full report to a file (the declared plan folder's `subagent-reports/{yymmdd}-{agent-name}-{model}.md`, or the configured fallback directory) and reply with a short summary plus the file path.

**Fails open when:** `last_assistant_message` is missing or not a string (no verdict without a readable report), and never re-fires on `stop_hook_active` re-entry — a subagent that complies after one block cannot be looped.

**Options:**

| Option                | Type  | Default                    | Description                                                          |
| --------------------- | ----- | -------------------------- | -------------------------------------------------------------------- |
| `threshold_chars`     | `int` | `4000`                     | Character length above which the SubagentStop is denied.             |
| `fallback_report_dir` | `str` | `untracked/agent-reports/` | Directory rendered in the deny message for non-plan-work dispatches. |

**Config example:**

```yaml
handlers:
  subagent_stop:
    subagent_report_size_blocker:
      enabled: true
      priority: 15
      options:
        threshold_chars: 4000
        fallback_report_dir: "untracked/agent-reports/"
```

---

#### subagent_handoff_gate

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `subagent_handoff_gate` |
| **Priority**   | 11                      |
| **Type**       | Blocking                |
| **Event**      | SubagentStop            |

**Description:** The stop half of `subagent_context_budget` (Plan 00471 L2). An agent that reached `hard_tokens` cannot stop until its handoff file exists (the path it was told, or the file it wrote under `handoff_globs`); `R-SUBAGENT-HANDOFF-MISSING`. After three blocked stops it allows, the worktree then being the handoff, so no agent is stranded. Silent while `hard_tokens` is `null`. Shares `subagent_context_budget`'s options.

**Options:** none of its own.

---

## UserPromptSubmit Handlers

These handlers run when the user submits a prompt.

#### usage_pause_gate

| Property       | Value              |
| -------------- | ------------------ |
| **Config key** | `usage_pause_gate` |
| **Priority**   | 9                  |
| **Type**       | Blocking           |
| **Event**      | UserPromptSubmit   |

**Description:** Pauses a session at its host usage ceiling (Plan 00479). When `hosts:` gives the host a `usage_ceiling` and a live usage window reaches it, the pause is recorded (`<session>.usage-paused`, also read by the ccy supervisor) and the model is told to `CronList`, `CronDelete` every cron, `CronCreate` ONE recurring resume cron on the schedule `*/10 * * * *` (no clock time, so no host time zone can misplace it), and to wind up its subagents (start none, let running ones finish), then stop. The directive travels as context on the prompt that trips the ceiling, because a UserPromptSubmit `block` reason reaches the user and never the model. While the record is live every other prompt (cron tick, supervisor message, human) is blocked before the model (`R-USAGE-PAUSE-PROMPT`), but each held prompt first re-checks the ceiling and lifts a pause that no longer applies. The owner can type `! bin/hooks-daemon usage-pause clear` in the paused session (or run it without the `!` in a terminal): it removes the pause and records an override until the latest reset among the windows over the ceiling (at most 8 days), during which no pause is started for that session below the usage backstop (95% of either window by default, `usage_backstop`; at the backstop the session is paused whatever the override says); `usage-pause status` shows it. A `/compact` prompt is never held, so a paused session can still compact. No session id, an unreadable record, or one that cannot be read back never pauses; a reset only seconds away still pauses, resuming two minutes after the reset. The resume cron's prompt starts `[tick:usage-resume]`: a tick before the resume time costs no model turn: it reads the usage snapshot, lifts the pause when a fresh reading (seen within 15 minutes) is under the ceiling, silently re-bases the recorded resume time when a fresh reading is still over on a different window, and is otherwise dropped (the same host-wide snapshot a held prompt already trusts); the first one at or after the resume time re-reads usage, and under the ceiling the record is cleared and the model is told to delete the resume cron, re-create the failsafe and declared crons and continue; still over it, the record is refreshed and the same resume cron stays in place.

**Fails open:** no ceiling for the host, an unknown hostname, no usage snapshot, no project context, or a record that cannot be written never pauses a session (a debug line says which). Never terminal.

**Options:** none.

**Config example:**

```yaml
handlers:
  user_prompt_submit:
    usage_pause_gate:
      enabled: true   # default; inert without a hosts: usage_ceiling
      priority: 9
```

---

#### evacuation_turn_marker

| Property       | Value                    |
| -------------- | ------------------------ |
| **Config key** | `evacuation_turn_marker` |
| **Priority**   | 43                       |
| **Type**       | Advisory                 |
| **Event**      | UserPromptSubmit         |

**Description:** Advances a per-session prompt count at every prompt, silently. `evacuation_recorder` keys a main-thread evacuation by that count, so an evacuation made in one turn does not protect a destroy in a later one. Never blocks.

#### git_context_injector

| Property       | Value                  |
| -------------- | ---------------------- |
| **Config key** | `git_context_injector` |
| **Priority**   | 20                     |
| **Type**       | Advisory               |
| **Event**      | UserPromptSubmit       |

**Description:** Injects current git status (branch, uncommitted changes) as context when the user submits a prompt. Helps Claude make better decisions by being aware of the repository state.

**Config example:**

```yaml
handlers:
  user_prompt_submit:
    git_context_injector:
      enabled: true
      priority: 20
```

---

#### failsafe_cron_blockage_suppressor

| Property       | Value                               |
| -------------- | ----------------------------------- |
| **Config key** | `failsafe_cron_blockage_suppressor` |
| **Priority**   | 37                                  |
| **Type**       | Blocking                            |
| **Event**      | UserPromptSubmit                    |

**Description:** Zero-token cadence for a session that is stably blocked only on human input (Plan 00298). When `auto_continue_stop` allows a Stop that declares this — `STOPPING BECAUSE: [awaiting-human] …`, or one of the legacy prose shapes it keeps as a fallback — it puts the session into the `awaiting-human` session mode (the daemon's session-modes registry, 24 hours). This handler recognises a DELIVERED failsafe-cron tick — the canonical prompt from `recovery_cron_advisor` — and, while the session is in a blocked mode (`awaiting-human`, or blocked on a goal), blocks the prompt before it ever reaches the model (Claude Code's documented `UserPromptSubmit` block behaviour). This is genuinely zero-token, unlike a convention/prompt-text backoff that still costs a full turn to read and act on.

**Backoff for a session that declares nothing (Plan 00337 Phase 4):** the declaration only ever covered sessions that said something, leaving every other session at a full model turn per hour indefinitely. The handler now also asks the daemon-side goal ledger whether work is owed — a state signal, rather than the agent's self-report, because a false "done" is the commonest way an agent stops wrongly and the cron is the net that catches it. Four cases:

| work owed | declared | outcome                                         |
| --------- | -------- | ----------------------------------------------- |
| yes       | no       | ALLOW every tick — the case the cron exists for |
| yes       | yes      | back off, capped                                |
| no        | yes      | DENY — Plan 00298's behaviour, unchanged        |
| no        | no       | back off, capped                                |

The backoff thins ticks to hourly, then every 2 hours, then every 4, and **never sparser** (`R-FAILSAFE-CRON-BACKED-OFF`), so a session interrupted by a rate limit still recovers once the limit lifts. Any genuine user prompt resets it to hourly. "Could not determine whether work is owed" is a third value, not a synonym for "no": on the undeclared path it counts as owed, so an unresolvable plan directory costs a wasted tick rather than a silently withdrawn safety net. Adding the ledger consult means this handler carries `HandlerTag.PLANNING` — a project that disables that tag now disables this handler too.

**Fails open everywhere:** no blocked mode, a mode recorded for a different session, an expired mode, an unreadable registry, an unreadable cadence file, or no resolvable project context all ALLOW the tick through unchanged — suppression is a positive assertion made only when every condition is individually verified, never the default. Only a genuine human prompt in the SAME session ends the blocked mode; a prompt in another session leaves it alone, and nothing but a new matching stop enters it again. The legacy `human-input-blockage-marker.json` file is no longer read.

**Several crons in one session (Plan 00388):** a prompt is the owner, and ends the blocked mode and resets the cadence, only if it carries no daemon tick sentinel. Every cron prompt the daemon supplies starts with one — `[tick:failsafe]` (the canonical prompt), `[tick:watchdog]` (`background_process_tracker`, now supplied verbatim) and `[tick:job:<id>]` (every `persistent_crons` job, as the assertor and the Stop enforcer render it) — so another cron's tick never ends the mode. A declared job's tick is also dropped while the session is in a blocked mode (`R-DECLARED-CRON-SUPPRESSED`, no backoff); the watchdog's is always delivered, because reaping runaway processes is not blocked on the human. A cron whose prompt the daemon never wrote — agent-composed, `/loop`, `ScheduleWakeup`, or one created before this change — still reads as the owner, which fails toward clearing. The old `FAILSAFE RECOVERY CHECK` literal stays recognised for failsafe crons created before the sentinel.

**Never terminal:** `idle_housekeeping_advisory` and `standing_authorisations` also key off the same canonical cron prompt and must keep running on every non-suppressed tick. A non-terminal DENY still survives later handlers regardless of registration order.

**Options:** none. A declaration expires 24 hours after it is recorded; the expiry is fixed. The retired `expiry_hours` option (and `idle_workable_issue_stop_gate`'s `marker_expiry_hours`) has no effect, and a config that still sets either gets a WARNING from startup validation and `config-validate`.

**Config example:**

```yaml
handlers:
  user_prompt_submit:
    failsafe_cron_blockage_suppressor:
      enabled: true
      priority: 37
```

**On by default** (dogfooding purpose, Plan 00298). Set `enabled: false` to restore unconditional hourly cron delivery.

---

#### branch_pool_pressure_prompt

| Property       | Value                         |
| -------------- | ----------------------------- |
| **Config key** | `branch_pool_pressure_prompt` |
| **Priority**   | 44                            |
| **Type**       | Advisory                      |
| **Event**      | UserPromptSubmit              |

**Description:** The prompt-side twin of `branch_pool_pressure_advisor` (Plan 00619): the same branch pool warning ladder, said on a prompt. At 90 percent of a pool's block point it warns on EVERY prompt until the pool drops below it; warn and strong levels are said once per session and are shared with the advisor, so one warning is not said twice. Never denies, never holds a prompt, never terminal.

```yaml
handlers:
  user_prompt_submit:
    branch_pool_pressure_prompt:
      enabled: true
      priority: 44
```

---

#### limit_rebrief

| Property       | Value            |
| -------------- | ---------------- |
| **Config key** | `limit_rebrief`  |
| **Priority**   | 39               |
| **Type**       | Advisory         |
| **Event**      | UserPromptSubmit |

**Description:** Answers a usage limit at the session's next prompt (Plan 00470 Task 3.2). A Notification hook cannot inject context, so `quota_resume_recorder` (Notification) writes down a `quota_auto_resume_fired`, `_stale` or `_disabled` notification in `limit-events.json` under the daemon's untracked dir, and this handler delivers a one-shot re-brief at the next prompt: what the notification said, the last recorded limit hit, where to look for what was in flight (the work queue first, then `git worktree list`, each worktree's `git status` and `git log -1`, the active plan's `JOURNAL/`), the agents the durable work queue records as still running (see `work_queue_rebrief`), and any agent recorded as killed. The event is then marked delivered.

It also names a BACKGROUND or teammate agent a session or weekly limit killed. A foreground dispatch's death is `agent_terminated_early_failure_detector`'s; a background agent reports its death through a prompt-borne notification instead. A prompt that OPENS with `<task-notification` and quotes the harness's `You've hit your session|weekly limit · resets` sentence, or with a `<teammate-message` carrying a failed `idle_notification` that quotes it, gets an advisory naming the agent (the notification's `<summary>` element, or its whole text with markup stripped when there is none; for a teammate, the `teammate_id`) and demanding a re-brief once the limit resets. The markup inside a `<task-notification>` is not documented upstream, so only the optional `<summary>` is read. A human prompt quoting the sentence is ignored.

Never denies, never terminal, fails open. No options. Remove `quota_resume_recorder` or set `enabled: false` to stop recording resumes.

```yaml
handlers:
  user_prompt_submit:
    limit_rebrief:
      enabled: true
      priority: 39
```

---

#### focus_mode_trigger

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `focus_mode_trigger` |
| **Priority**   | 41                   |
| **Type**       | Advisory             |
| **Event**      | UserPromptSubmit     |

**Description:** The focus command (Plan 00501 Task 3.1). A genuine human prompt that STARTS with `hooks-daemon focus <task>` (any case; the speech-to-text spellings `hooks daemon` and `hooks demon` also work) puts that session, and only that session, into the `focus` session mode; `hooks-daemon focus off` (or `done`, `end`, `disable`) ends it. Each states one context line, and the prompt still reaches the model with its task. A line the ccy supervisor typed, a cron tick or a notification never toggles focus.

While focused, every `drives_autonomy` handler is skipped for the session (so `goal_injection` writes no `.goal-intent`), declared `persistent_crons` ticks are dropped, the failsafe tick is delivered with the line "focus mode: the active task is <task>; other plans are out of scope" (`failsafe_cron_blockage_suppressor`), and `auto_continue_stop` gives a one-line focus reminder instead of the goal-ledger challenge. Entering focus clears an existing goal once: the goal-clear signal is written, so the ccy supervisor types `/goal clear` at its next idle; without the supervisor, a human must type it. Focus lasts 12 hours, renewed by each genuine human prompt, and its expiry is stated once at the next prompt.

The same operations are available as `/mode focus <task>`, `/mode focus off`, `hooks-daemon session-mode get|focus <task>|focus off` and the `get_session_modes`, `enter_focus` and `exit_focus` IPC actions. Never denies, never gated by autonomy, never terminal. A registry failure is logged at WARNING and, on a command, stated to the agent. No options. Every session mode, what each suppresses and how each ends: [CLAUDE/SessionModes.md](../../CLAUDE/SessionModes.md).

```yaml
handlers:
  user_prompt_submit:
    focus_mode_trigger:
      enabled: true
      priority: 41
```

---

#### owner_directives_register

| Property       | Value                       |
| -------------- | --------------------------- |
| **Config key** | `owner_directives_register` |
| **Priority**   | 54                          |
| **Type**       | Advisory                    |
| **Event**      | UserPromptSubmit            |

**Description:** Replays the owner's recorded directives to a team coordinator seat, so a directive given once is checked rather than asked again (Plan 00636 Task 2.2, s3). Each directive is recorded once in `options.directives`; a repeated id or wording collapses to one entry. Silent until the register holds a valid entry. It speaks on the first human prompt of a session and every `prompt_interval` human prompts after, on a seat the role probe does not rule out: a declared `coordinator`, a coordinator duty, an unreadable role or an unresolved probe (as `owner_wait_stop_guard` arms). A declared worker, no team and a sub-agent are untouched; machine turns (cron ticks, supervisor lines) neither count nor deliver. The replay is a recorded request, not a fresh human instruction and not a citable human approval. It never denies and is never terminal. A malformed option or entry is skipped with a WARNING. Not built: detecting a repeated directive from the bus, writing a directive into the register, and detecting a seat that re-asked one.

| Option            | Default | Description                                                                           |
| ----------------- | ------- | ------------------------------------------------------------------------------------- |
| `directives`      | `[]`    | List of `{id, text}` (up to 20; text up to 400 characters); a repeat is recorded once |
| `prompt_interval` | `10`    | Replay on the first human prompt, then every N human prompts (integer 1..1000)        |

**Config example:**

```yaml
handlers:
  user_prompt_submit:
    owner_directives_register:
      enabled: true   # default
      priority: 54
      options:
        directives:
          - id: no-squash
            text: Never squash-merge; use a merge commit.
```

---

#### standing_authorisations

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `standing_authorisations` |
| **Priority**   | 57                        |
| **Type**       | Advisory                  |
| **Event**      | UserPromptSubmit          |

**Description:** Gives a project a durable place to record a standing request it has genuinely made. Several instructions an agent receives are conditional on the user having asked ("do not do X unless the user requested it"); those instructions are not wrong, but a request made in conversation is gone by the next session while the restriction is restated on every subsequent request. This handler replays recorded authorisations so the condition stays satisfied.

It is a filing cabinet, not a countermand. A test asserts that no entry's text contains *ignore*, *disregard*, *override*, *overrule* or *bypass*, and that every entry attributes the request to the project and names the config key holding it — an authorisation that cannot be audited is not a request, and one that cannot be revoked is not one either.

**Nothing is authorised by default.** The handler ships enabled so the options are discoverable; every built-in entry ships disabled. Every other default-on handler in this daemon *adds* a restriction — this one relaxes one, and shipping that active would have the daemon assert consent nobody gave. An entry is on only when it says exactly `enabled: true`, and every entry naming the same id must say so.

**`daemon-auto-upgrade`** (Plan 00625) lets the agent upgrade the daemon to the latest *published* release without asking, by running the hooks-daemon skill's upgrade with `--unattended` and finishing the skill's steps. It never covers a MAJOR bump, anything the pre-deploy gate lists under READ THIS FIRST, a release in progress, uncommitted changes to the paths the upgrade rewrites, or a version whose unattended attempt already failed; those need a human (the scripts enforce this, the text only states it). The session-start version check says `AUTO-UPGRADE AUTHORISED` when the local pre-check passes. **It is inert for now:** until Plan 00625 Phase 9 makes the unattended route verify the release tag's signature against the project's signers file, enabling it injects nothing and the version check never invites an unattended upgrade. Once wired it will be rolled out one project at a time, and only a plain YAML `true` opts in (`yes`, `on` and `True` do not). To opt in:

```yaml
          - id: daemon-auto-upgrade
            enabled: true
```

**Options:**

| Option                       | Type  | Default | Description                                                                                                                                                                                                                           |
| ---------------------------- | ----- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `authorisations`             | list  | `[]`    | List of `{id, enabled}` entries. Built-in ids: `subagent-delegation`, `workflow-orchestration`, `commit-push-cadence`, `scratch-expired-cleanup`, `daemon-auto-upgrade`, all default off. An unrecognised id is ignored, never fatal. |
| `prompt_interval`            | int   | `5`     | Reinforce after this many HUMAN prompts since the last delivery (Plan 00283). Automated turns do not count.                                                                                                                           |
| `interval_minutes`           | float | `15`    | Reinforce once this many minutes have elapsed since the last delivery, whichever fires first with `prompt_interval` (Plan 00283).                                                                                                     |
| `supervisor_channel_enabled` | bool  | `false` | Opt-in (Plan 00283). When on AND a ccy supervisor is armed+live, a due reinforcement is typed by the supervisor as a real user-role line instead of folded hook-context; fails open to hook-context otherwise. See the caution below. |

The first two built-in ids are separate because the restrictions they answer are separate: authorising sub-agent delegation says nothing about authorising multi-agent workflow orchestration.

**Delivery cadence (why UserPromptSubmit):** measured, not assumed. Against a real 37,475-record transcript spanning 18 compactions, `SessionStart` proved to be a different transport (`hook_system_message`, appearing zero times in `hook_additional_context`) whose full payload was delivered exactly **once** — the prevailing `is_resume_session` gate is a transcript-size heuristic that is true for every post-compaction session. `UserPromptSubmit` delivered **198** times, one per prompt. Since the instruction being answered lives in a system prompt re-sent on every request, only a per-prompt channel keeps pace with it.

**Bounded cadence, not one-per-prompt (Plan 00283).** The original mechanism injected the short-form text on *every* prompt — reliable but noisy, and it rode along on every automated failsafe-recovery tick. It now delivers the **full** text once per session to establish it, then reinforces only on whichever comes first: `prompt_interval` human prompts or `interval_minutes` elapsed. The 00223 reliability finding is preserved by a *different* mechanism rather than abandoned — the reinforcement still arrives many times per session and still survives compaction; only the redundant one-per-prompt repeats are dropped, and the silence between reinforcements is **bounded** (at most `prompt_interval` prompts / `interval_minutes`), nothing like the unbounded once-ever silence that made SessionStart injection fail. Automated turns (a failsafe-recovery cron tick, a goal-injection line, or the handler's own supervisor-typed reinforcement) are recognised by their machine-origin markers and neither advance the counter nor earn a reinforcement — that both removes the cron-tick spam and gives the supervisor-channel loop-guard for free.

**Supervisor channel (opt-in, `supervisor_channel_enabled`, default off).** Where the ccy PTY supervisor is armed and live, a due reinforcement can be routed through it as a **real typed user-role line** — a stronger channel than folded hook-additional-context — by writing a `<session>.standing-auth-intent` signal the supervisor consumes at its next idle choke point (the same contract as `goal_injection`'s `*.goal-intent`). A fail-closed verbatim machine-origin header gates the signal so anything able to write the file cannot smuggle arbitrary text into a typed line. The first (establishing) delivery of a session is always immediate hook-context; only later reinforcements route. It **fails open** to folded hook-context whenever the channel is off, no supervisor is armed, or the signal write fails, so a reinforcement is never silently lost. **Leave it off unless the deployed supervisor already supports the signal:** a running supervisor only learns to consume it on a ccy *relaunch* (not a daemon restart), so enabling it against an older supervisor would route reinforcements to a signal nothing reads and drop them.

**Config example:**

```yaml
handlers:
  user_prompt_submit:
    standing_authorisations:
      enabled: true
      priority: 57
      options:
        authorisations:
          - id: subagent-delegation
            enabled: true
          - id: workflow-orchestration
            enabled: false
```

Remove an entry (or set `enabled: false`) to withdraw that authorisation. Note this only makes a recorded request visible to the agent — it does not, and cannot, change what the agent is permitted to do.

---

## Notification Handlers

#### quota_resume_recorder

| Property       | Value                   |
| -------------- | ----------------------- |
| **Config key** | `quota_resume_recorder` |
| **Priority**   | 50                      |
| **Type**       | Advisory                |
| **Event**      | Notification            |

**Description:** Records a `quota_auto_resume_fired`, `quota_auto_resume_stale` or `quota_auto_resume_disabled` notification (session, type, time; never the notification's text) in `limit-events.json` under the daemon's untracked dir, bounded to the newest 50. A Notification hook cannot block or inject context, so the recorded event is acted on by `limit_rebrief` at the next prompt. Every other notification type is ignored. Silent, never terminal, fails open.

```yaml
handlers:
  notification:
    quota_resume_recorder:
      enabled: true
      priority: 50
```

`notification_logger`, which appended every Notification event to a JSONL file nothing read, was removed in Plan 00237. A project-level handler can still be registered under `notification` in the usual way.

---

## PermissionRequest Handlers

#### auto_approve_reads

| Property       | Value                |
| -------------- | -------------------- |
| **Config key** | `auto_approve_reads` |
| **Priority**   | 10                   |
| **Type**       | Blocking             |
| **Event**      | PermissionRequest    |

**Description:** Automatically approves file read permission requests to reduce permission prompt friction. Write operations still require manual approval.

**Config example:**

```yaml
handlers:
  permission_request:
    auto_approve_reads:
      enabled: true
      priority: 10
```

---

## StatusLine Handlers

These handlers generate the terminal status line displayed by Claude Code. They build segments that are concatenated into a single status display. For a plain-English explanation of any icon and what its current value means, run `bin/hooks-daemon status-line-explained` (or `/hooks-daemon status-line-explained` as a skill command).

#### git_repo_name

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `git_repo_name` |
| **Priority**   | 3               |
| **Type**       | Advisory        |
| **Event**      | StatusLine      |

**Description:** Shows the git repository name at the start of the status line. Cached for performance.

---

#### account_display

| Property       | Value             |
| -------------- | ----------------- |
| **Config key** | `account_display` |
| **Priority**   | 5                 |
| **Type**       | Advisory          |
| **Event**      | StatusLine        |

**Description:** Reads and displays the Claude account username from `~/.claude/.last-launch.conf`.

---

#### model_context

| Property       | Value           |
| -------------- | --------------- |
| **Config key** | `model_context` |
| **Priority**   | 10              |
| **Type**       | Advisory        |
| **Event**      | StatusLine      |

**Description:** Formats a colour-coded model name (blue for Haiku, green for Sonnet, orange for Opus) with effort level, plus a colour-coded context window usage percentage using quarter-circle icons.

---

#### downgrade_indicator

| Property       | Value                 |
| -------------- | --------------------- |
| **Config key** | `downgrade_indicator` |
| **Priority**   | 11                    |
| **Type**       | Advisory              |
| **Event**      | StatusLine            |

**Description:** Surfaces a silent model-family downgrade (Anthropic's safety classifier substituting the session model, e.g. fable to opus, with `scope: session`). Tracks each session's high-water model-family rank (haiku=0, sonnet=1, opus=2, fable=3; `mythos` canonicalises to fable) in a small per-session state file, keyed by session id so a genuinely-fresh session starting on a high-ranked model is never mislabelled a downgrade. Renders a compact warning segment naming the drop (high-water family, an arrow, current family) only while the current render's family ranks below the recorded high-water; silent on a first render, a new high, a recovered render, or an unrecognised model id.

**Options:**

| Option         | Type | Default                   | Description                                                                                           |
| -------------- | ---- | ------------------------- | ----------------------------------------------------------------------------------------------------- |
| `emoji`        | str  | `⚠️`                      | Emoji prefix rendered ahead of the family names.                                                      |
| `label_format` | str  | `{emoji}{high}→{current}` | Placeholders: `{emoji}`, `{high}` (recorded high-water family), `{current}` (family this render saw). |
| `color`        | str  | bold red ANSI code        | ANSI escape sequence wrapping the rendered label.                                                     |

```yaml
handlers:
  status_line:
    downgrade_indicator:
      enabled: true
      priority: 11
```

---

#### git_branch

| Property       | Value        |
| -------------- | ------------ |
| **Config key** | `git_branch` |
| **Priority**   | 20           |
| **Type**       | Advisory     |
| **Event**      | StatusLine   |

**Description:** Shows the current git branch name in the status line, with magicmonty-style status icons (↑N ahead, ↓N behind, ●N staged, ✚N changed, ✖N conflicts, …N untracked, ⚑N stashed).

**Options:**

| Option                   | Type | Default | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| ------------------------ | ---- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `auto_fetch`             | bool | `true`  | Keep remote-tracking refs fresh with a TTL-gated background `git fetch`. The ahead/behind counts compare against LOCAL remote-tracking refs, which are only as fresh as the last fetch — without this, a long-lived daemon shows "in sync" forever while the remote moves on. The fetch runs in a daemon thread (never on the render path), non-interactively (`GIT_TERMINAL_PROMPT=0`, SSH batch mode — it can never hang on a credential prompt), and failures are silently tolerated (offline use is unaffected). |
| `fetch_interval_seconds` | int  | `300`   | Minimum seconds between background fetches per repository. The first status-line render after daemon start always triggers a fetch.                                                                                                                                                                                                                                                                                                                                                                                  |

```yaml
handlers:
  status_line:
    git_branch:
      enabled: true
      options:
        auto_fetch: true
        fetch_interval_seconds: 300
```

---

#### daemon_stats

| Property       | Value          |
| -------------- | -------------- |
| **Config key** | `daemon_stats` |
| **Priority**   | 30             |
| **Type**       | Advisory       |
| **Event**      | StatusLine     |

**Description:** Shows daemon uptime, memory usage, log level, and error count in the status line.

---

#### spend_meter

| Property       | Value         |
| -------------- | ------------- |
| **Config key** | `spend_meter` |
| **Priority**   | 17            |
| **Type**       | Advisory      |
| **Event**      | StatusLine    |

**Description:** The running-subagents segment (Plan 00471 L7, issue #133): `| ⚙ 2 agents (opus, sonnet) · 140k`. It shows only while sub-agents run: the count, their model families and the largest live context, from the snapshot the Stop/SubagentStop sensors and `spawn_rate_advisor` refresh (hidden when older than 15 minutes). A red `2 unmeasured` is appended only when non-zero (a gate call that could not read an agent's transcript; an agent with no reply yet is not counted), and shows alone when no agent runs. The cumulative spend is not on the bar; `hooks-daemon spend` prints the full ledger.

---

#### session_mode_indicator

| Property       | Value                    |
| -------------- | ------------------------ |
| **Config key** | `session_mode_indicator` |
| **Priority**   | 18                       |
| **Type**       | Advisory                 |
| **Event**      | StatusLine               |

**Description:** This session's session modes (Plan 00501): `| ⚑ focus: <task>` or `| ⚑ awaiting-human +1`. It shows the top mode by precedence (usage-paused > goal-blocked > awaiting-human > focus > unattended) and how many more are active, and nothing when no mode is. A red `⚑ modes unreadable` or `⚑ usage-pause record unreadable` means the mode state could not be read. `hooks-daemon mode-history` lists every session's modes and recent transitions. The modes themselves: [CLAUDE/SessionModes.md](../../CLAUDE/SessionModes.md).

---

## WorktreeCreate Handlers

#### worktree_create

| Property       | Value                     |
| -------------- | ------------------------- |
| **Config key** | `worktree_create`         |
| **Type**       | Path-returning (terminal) |
| **Event**      | WorktreeCreate            |

**Description:** Creates the git worktree for an `isolation: "worktree"` agent or a `--worktree` session at `.claude/worktrees/<slug>-<hash>/` and returns that path. The `git worktree add` runs on a budget scaled to host load (the base on an idle host, growing with load per CPU up to the ceiling). A timed-out add is undone, and when the undo leaves nothing behind it is retried ONCE on a budget scaled from a fresh load reading; any other git error (an existing branch or path) is never retried. If the retry fails too, the deny says one automatic retry was already made. `seed` lists git-ignored files to link or copy into the new worktree (see `check-worktree-seed`).

A file the `secret_file_guard` protects (a vault password file, say) may be seeded in `mode: symlink`, never in `mode: copy`: a copy is refused because it puts the content at a second path, while a link makes nothing new, and the guard judges a read through it as a read of the file. A recursive read that follows links below its root (`grep -R`, `rg -L`, `find -L`, `find -exec`, `zip`, `diff -r`, `tar`, `cp`, `xargs`) is judged on what lies behind each link, and a link it cannot resolve is denied; `grep -r`, `rg` and `git grep` follow no link below their root and are not affected, unless handed a glob (`grep -r x *`), whose expansion they do follow. Each protected link is logged to `worktree-seed-protected-links.jsonl` in the main checkout's daemon `untracked/` directory. A worktree made by hand with `git worktree add` never fires the creation hook, so run `hooks-daemon seed-worktree <worktree>` to apply the same list to it. The command takes only the worktree and links nothing the config does not list, so what is linked stays the config's decision; a protected link entry must also be listed in the config committed on the repository's default branch, with the main checkout on that branch (a detached HEAD or another branch has no baseline and refuses it), so an uncommitted edit to the seed list cannot link a protected path. Creation applies the same check, reading the same config (the main checkout's, on disk); an unreadable one refuses.

**Refusals.** A refusal the handler chooses (an unusable or uncommitted-protected seed entry) is a deny under `R-WORKTREE-CREATE-REFUSED` carrying the reason in its own words: no path is returned, exit 1, and it is not logged as a crash (`bin/hooks-daemon explain-rule R-WORKTREE-CREATE-REFUSED`). A branch-pool refusal (the cap, dormancy) has the same single headline, names the pool's rule (e.g. `R-BRANCH-WIP-CAP`) and its `explain-rule` command in the body, and is recorded under that rule's ID. If a seed placement fails after `git worktree add` has run, the worktree and branch just made are removed and the refusal says so; nothing is left half-seeded.

**Options:**

| Option                | Default  | Meaning                                                                                                                                                                                  |
| --------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `seed`                | none     | Files seeded into the worktree on creation                                                                                                                                               |
| `add_base_seconds`    | `30`     | Idle-host budget of one `git worktree add`; a positive number, at most `add_ceiling_seconds`                                                                                             |
| `add_ceiling_seconds` | `120`    | Most a loaded host can stretch one add to; a positive number, at most `120` (the WorktreeCreate event deadline is sized for it).                                                         |
| `seed_from`           | `remote` | `remote` starts the new branch at the fetched remote default (the last-fetched copy if the fetch fails, local HEAD if there is none); `head` starts it at the main checkout's local HEAD |

A value that fails validation is reported at session start and that option runs on its default.

---

## Quick Reference Table

### All Blocking Handlers

Priorities below are the **shipped defaults** from `constants/priority.py`. Several handlers share a priority; ties run in registration order.

| Config Key                      | Event             | Priority | What It Blocks                                                                  |
| ------------------------------- | ----------------- | -------- | ------------------------------------------------------------------------------- |
| `destructive_git`               | PreToolUse        | 10       | git reset --hard, clean -f, push --force, branch -D, etc.                       |
| `sed_blocker`                   | PreToolUse        | 10       | the word sed in a Bash command, bar four narrow exemptions                      |
| `curl_pipe_shell`               | PreToolUse        | 10       | curl/wget piped to bash/sh                                                      |
| `lock_file_edit_blocker`        | PreToolUse        | 10       | Direct editing of lock files                                                    |
| `write_protected_paths`         | PreToolUse        | 18       | Agent writes to a configured read-only path                                     |
| `scratch_unowned_entry`         | PreToolUse        | 46       | A new scratch entry not stamped in a ttl folder (unless set to `advise`/`off`)  |
| `pip_break_system`              | PreToolUse        | 10       | pip --break-system-packages                                                     |
| `sudo_pip`                      | PreToolUse        | 10       | sudo pip install                                                                |
| `host_command_guard`            | PreToolUse        | 10       | docker host-root mount, gh auth token, non-PyPI pip index, crontab -r           |
| `ask_user_question_blocker`     | PreToolUse        | 10       | AskUserQuestion without an `ASKING BECAUSE:` prefix                             |
| `daemon_location_guard`         | PreToolUse        | 11       | cd/pushd into .claude/hooks-daemon/                                             |
| `absolute_path`                 | PreToolUse        | 12       | Relative paths in Read/Write/Edit                                               |
| `error_hiding_blocker`          | PreToolUse        | 13       | Code that silently swallows errors                                              |
| `project_containment`           | PreToolUse        | 14       | Writes whose target is named outside the repository root                        |
| `security_antipattern`          | PreToolUse        | 14       | Dangerous constructs (eval, shell exec, deserialization, XSS, creds)            |
| `artifact_publish_blocker`      | PreToolUse        | 14       | Publishing an artefact (a claude.ai URL outside the project)                    |
| `issue_filing_gate`             | PreToolUse        | 14       | gh issue create against the daemon's tracker with a hand-written body           |
| `subagent_cron_delete_blocker`  | PreToolUse        | 14       | CronDelete inside a subagent (the coordinator's own is unaffected)              |
| `subagent_worktree_write_guard` | PreToolUse        | 14       | A subagent's Write/Edit into another checkout of its repository                 |
| `write_clobber_guard`           | PreToolUse        | 16       | Write to an existing file not read this session                                 |
| `worktree_file_copy`            | PreToolUse        | 15       | cp/mv/rsync between worktrees                                                   |
| `pipe_blocker`                  | PreToolUse        | 15       | Expensive commands piped to tail/head                                           |
| `dangerous_permissions`         | PreToolUse        | 15       | chmod 777, chmod a+rwx                                                          |
| `tdd_enforcement`               | PreToolUse        | 15       | Production code without tests (11 languages)                                    |
| `root_recursion_guard`          | PreToolUse        | 13       | Recursive scans rooted at /, /home, $HOME, ...                                  |
| `self_matching_process_probe`   | PreToolUse        | 17       | A pgrep/pkill/ps-grep probe that matches the calling shell's own argv           |
| `long_running_command_guard`    | PreToolUse        | 40       | A long foreground Bash call in the main thread (opt-in; use run_in_background)  |
| `github_auto_close_keywords`    | PreToolUse        | 18       | GitHub auto-closing keyword refs (Fixes #N) in git/gh pr messages               |
| `git_stash`                     | PreToolUse        | 20       | git stash creation (deny by default; configurable)                              |
| `detached_head_commit_guard`    | PreToolUse        | 20       | A commit-producing git command while HEAD is detached                           |
| `git_message_backtick`          | PreToolUse        | 20       | Backticks in a double-quoted git -m (bash executes them)                        |
| `ancestry_preserving_merge`     | PreToolUse        | 19       | git merge --squash, gh pr merge --squash/--rebase (severs ancestry)             |
| `merge_to_main_approval`        | PreToolUse        | 20       | git merge/pull/gh pr merge into main without a human's approval (opt-in)        |
| `qa_suppression`                | PreToolUse        | 30       | noqa, type: ignore, eslint-disable, nolint, ... (all langs)                     |
| `plan_number_helper`            | PreToolUse        | 30       | Broken plan number discovery commands                                           |
| `plan_status_snapshot`          | PreToolUse        | 30       | Records a PLAN.md's pre-write status for `goal_injection` (never blocks)        |
| `plan_journal_guard`            | PreToolUse        | 31       | A plan journal entry written by hand (use `mkplan.bash --journal`)              |
| `comment_changelog`             | PreToolUse        | 31       | Changelog narrative in a comment (`Prior <version>:`, dated entries)            |
| `subagent_full_qa_blocker`      | PreToolUse        | 32       | A declared full-suite QA run inside a sub-agent (opt-in)                        |
| `comment_size`                  | PreToolUse        | 33       | Over-long comments growing past the size limit                                  |
| `markdown_organization`         | PreToolUse        | 35       | Disorganised markdown; untracked Claude memory writes                           |
| `lsp_enforcement`               | PreToolUse        | 38       | Grep/rg used for symbol lookups (use LSP)                                       |
| `reference_repo_freshness`      | PreToolUse        | 39       | Reading a governed reference clone that is stale or unverified                  |
| `subagent_context_budget`       | PreToolUse        | 39       | A subagent's non-handoff tool calls past hard_tokens (hard band off)            |
| `resume_guard`                  | PreToolUse        | 39       | A SendMessage cold-resuming a large stopped agent (mode: deny)                  |
| `subagent_handoff_gate`         | SubagentStop      | 11       | An over-hard-budget agent's stop with no handoff file (three blocks max)        |
| `branch_creation_guard`         | PreToolUse        | 40       | a new branch while open work branches are at branches.wip.cap                   |
| `gh_issue_comments`             | PreToolUse        | 40       | gh issue view without --json comments                                           |
| `gh_pr_comments`                | PreToolUse        | 40       | gh pr view without --json comments                                              |
| `plan_time_estimates`           | PreToolUse        | 40       | Time estimates in plan docs                                                     |
| `npm_command`                   | PreToolUse        | 50       | Non-llm: npm commands                                                           |
| `github_issue_assignment_guard` | PreToolUse        | 53       | Issue-tied work on an unclaimed, foreign or unapproved-author issue             |
| `validate_instruction_content`  | PreToolUse        | 50       | Ephemeral content in CLAUDE.md                                                  |
| `branch_reject_dispatch_gate`   | PreToolUse        | 59       | A branch-reject reviewer dispatch without its exact, unused, Opus review prompt |
| `auto_continue_stop`            | Stop              | 15       | Stops after confirmation questions                                              |
| `auto_approve_reads`            | PermissionRequest | 10       | (Approves) read-only tools in bypassPermissions mode                            |

### All Advisory Handlers

| Config Key                       | Event            | Priority | What It Does                                     |
| -------------------------------- | ---------------- | -------- | ------------------------------------------------ |
| `verification_result_gate`       | PreToolUse       | 34       | Verifier result unconsumed before a mutator      |
| `bash_safe_mode`                 | PreToolUse       | 36       | Opt-in safe-prelude forcer (ships disabled)      |
| `staged_lint_gate`               | PreToolUse       | 43       | Syntax check (workflows: actions-qa) over staged |
| `plan_close_approval`            | PreToolUse       | 43       | A human closes a plan when the key says so       |
| `global_npm_advisor`             | PreToolUse       | 40       | Suggests npx over global installs                |
| `plan_workflow`                  | PreToolUse       | 45       | Guidance for plan creation                       |
| `web_search_year`                | PreToolUse       | 55       | Warns about outdated search years                |
| `british_english`                | PreToolUse       | 60       | Warns about American spellings                   |
| `spawn_rate_advisor`             | PreToolUse       | 60       | Live-agent cap and five-hour limit on a spawn    |
| `review_round_advisor`           | PreToolUse       | 60       | Review round count per plan or branch (opt-in)   |
| `subagent_tier_advisor`          | PreToolUse       | 60       | Cheaper tier, or a floor, on a dispatch          |
| `workflow_fanout_advisor`        | PreToolUse       | 60       | A Workflow script's fan-out and tier             |
| `dispatch_model_recorder`        | PostToolUse      | 33       | Joins the resolved model onto the tier row       |
| `branch_reject_agent_binder`     | PostToolUse      | 33       | Binds a reviewer dispatch to its agent id        |
| `branch_reject_verdict_recorder` | SubagentStop     | 13       | Records a reviewer's verdict from its stop       |
| `background_task_recorder`       | Stop             | 9        | Records finished agent tasks for the live count  |
| `spend_meter`                    | StatusLine       | 17       | Running subagents, unmeasured calls (red)        |
| `validate_eslint_on_write`       | PostToolUse      | 10       | Runs ESLint after .ts/.tsx writes                |
| `command_hints`                  | PostToolUse      | 28       | Config-driven reminder after a command           |
| `goal_injection`                 | PostToolUse      | 30       | Goal-intent signal on plan flip to In Progress   |
| `optimal_config_checker`         | SessionStart     | 52       | Audits Claude Code settings                      |
| `git_filemode_checker`           | SessionStart     | 53       | Warns when core.fileMode=false                   |
| `pre_push_hook_gap_checker`      | SessionStart     | 53       | Warns when core.hooksPath bypasses pre-push hook |
| `suggest_status_line`            | SessionStart     | 55       | Suggests status line setup                       |
| `version_check`                  | SessionStart     | 55       | Checks for daemon updates                        |
| `plan_qa_sweep`                  | SessionStart     | 57       | Reports plan-tree drift once a session           |
| `contract_staleness`             | SessionStart     | 60       | Advises a hooks-contract audit or review refresh |
| `git_context_injector`           | UserPromptSubmit | 20       | Injects git status context                       |
| `nitpick.hedging_language`       | Nitpick          | 20       | Detects guessing language per turn               |

---

## Disabling a Handler

To disable any handler, set `enabled: false` in your config:

```yaml
handlers:
  pre_tool_use:
    sed_blocker:
      enabled: false  # Allow sed commands
```

## Handler Priority System

Priority determines execution order. Lower numbers run first. The priority
bands are documented once, in the agent-tree
[Priority Guide](../../CLAUDE/HANDLER_DEVELOPMENT.md#priority-guide); the band
boundaries derive from `PriorityRange` in
`src/claude_code_hooks_daemon/constants/priority.py`.

When two handlers have the same priority, they run in registration order.
