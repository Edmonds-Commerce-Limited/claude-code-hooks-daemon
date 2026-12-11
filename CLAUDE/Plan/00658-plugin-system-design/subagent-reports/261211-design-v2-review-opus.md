# Plan 00658: independent re-review of DESIGN.md v2 (Opus)

Read-only review of [DESIGN.md](../DESIGN.md) v2 and [PLAN.md](../PLAN.md) against the code on this branch
(`origin/main` plus the plan). `src/` means `src/claude_code_hooks_daemon/`.

**Verdict: one blocker.** The B1 clamp as written doesn't close the hole. That's because the chain keeps the *first*
restrictive result, not the strictest one. v2 is a real improvement otherwise. It meets R1 to R4 and R6 to R8 in
substance. R5 has three gaps. In each one a plugin failure can still roll back or stall an upgrade (S1 to S3).

## BLOCKER

### X1. The B1 clamp ("plugin ALLOW/ASK/DEFER become non-terminal") leaves a plugin ASK owning the outcome

- In `src/core/chain.py:1163-1164`, `final_result` is replaced only when the new result is restrictive *and* the held
  one is not:
  `if final_result is None or (restrictive and not is_restrictive(final_result.decision)): final_result = result`.
  ASK and DEFER are restrictive (`:66-68`, `is_restrictive` `:90-92`). `decided_by` also goes to the first
  restrictive handler (`:1160-1161`).

- So suppose a plugin at priority 1 returns ASK, and §9 makes it non-terminal. The chain carries on, a built-in DENY
  runs, and **the ASK is still the final decision**. The built-in deny turns into an ask, which is exactly B1. Making the
  ASK non-terminal changes which handlers *run*. It doesn't change which result *wins*. DEFER has the same problem.

- The timeout path keeps the same "first wins" rule (`finished.leading_result()`, `decided_by=next(...denials)`,
  `:916-922`), so the fix has to cover that path too.

- §9's "A plugin's DENY may end the chain. It is never less strict than what follows" holds for permission strength.
  But a terminal plugin DENY also stops every later built-in from running, including side-effect handlers and
  recorders (`commit_side_effects`, `:1350`). That should be stated or prevented.

- **Fix:** for plugin-origin results, also clamp *selection*:

  - a later DENY must replace a held plugin ASK or DEFER, and `decided_by` must follow it, in both the loop and the
    timeout path; or
  - rank `final_result` by severity (DENY > ASK > DEFER) whenever the holder is plugin-origin; or
  - take the earlier review's alternative: a priority floor, so that no plugin handler runs before the built-in
    SAFETY guards for that event.

  Task 3.2 needs a test where a plugin ASK at priority 1 is followed by a built-in DENY, and DENY must win.

## SHOULD-FIX

### S1. R5: Step 16.5 of unattended upgrade would roll back on a plugin load failure, if plugins follow the project-handler model

- `scripts/upgrade_version.sh:1913-1939`: unattended, `validate-project-handlers` failing means `exit 1` and a
  snapshot rollback ("so no project guard is silently dropped").
- §8 says a plugin load failure is "recorded like a broken project handler". If Task 3.4 reuses that validation, or
  adds a parallel one, an upgrade that breaks a plugin import gets **rolled back**, which blocks the daemon upgrade.
- §7 says "post-upgrade runs `plugins status`, information never a gate". That needs to be explicit for
  Steps 15, 16 and 16.5, attended and unattended alike, with a test.

### S2. R5: config-load failures from plugins can stop the daemon starting

- §4 validates `options` "against the plugin's config_schema.py" and refuses a misspelt option "at config load".
- §5 reads the lock "as part of the single `Config` load".
- If either failure raises out of the `Config` load, the daemon won't start. Unattended, Step 15 then rolls the upgrade
  back (`scripts/upgrade_version.sh:1847-1860`). That contradicts §8's "no plugin failure stops the daemon", which
  lists only manifest, import, version, lock and clone failures.
- Importing `config_schema.py` at config load also runs plugin code wherever `Config` is loaded, including every CLI
  command.
- **Fix:** schema and lock problems degrade that one plugin; they never fail the `Config` load.

### S3. A `deny` stand-in blocks its own fix

- §8: the stand-in "denies tool use" on the manifest's events, and its message says "run
  `hooks-daemon plugins install` or remove it".
- If the events include PreToolUse, that Bash call is denied too, and so is the Edit of `hooks-daemon.yaml` that would
  remove the plugin. The agent can't recover. And after a daemon upgrade that breaks the plugin's import, the session
  is stuck, which goes against R5 in spirit.
- **Fix:** exempt the `hooks-daemon` CLI and the daemon config file from the stand-in, or limit it to the tools the
  guard actually judges.

### S4. Plugin ALLOW on PermissionRequest can still be the final verdict

- With the clamp, a plugin ALLOW is non-terminal. But if nothing restrictive follows, it stays `final_result` and
  approves the permission request.
- §9 lists "end a chain with anything but DENY" as something a plugin cannot do. In practice a plugin can still
  auto-approve any permission request a built-in doesn't object to.
- **Fix:** state that this is allowed, or drop a plugin ALLOW on PermissionRequest to "no decision".

### S5. §11's `write_protected_paths` control is weaker than stated

- The handler is **off by default**, and it does nothing without a project-supplied `paths` list
  (`src/handlers/pre_tool_use/write_protected_paths.py:802-804`, docstring `:8-9`). "Task 3.4 adds both paths" means
  either turning it on by default for every project, which is a behaviour change with its own config-changes manifest,
  or a default path list that is ignored while the handler is disabled.

- It also can't make "only the `plugins` CLI change them" true. The docstring says it guards against "an agent's
  mistake, not ... a process" (`:17-18`). An agent can itself run:

  - `plugins require <name> <evil-url> <constraint>`, which is a new name, so the source-change refusal doesn't apply;
  - `plugins update`.

  It can also edit `plugins.require` in `.claude/hooks-daemon.yaml`.

- The honest statement is the one §11 already makes in the row before: the daemon loads the working-tree lock on
  restart, before review. Drop or soften the "only the CLI" claim, and say whether a newly added plugin needs a human
  step.

### S6. §6's state table needs work: the helpers don't support it as written

- `coordinator_advisory_armed` is coordinator-only (`ROLE_COORDINATOR` is hard-coded, `src/utils/team_role_gate.py:137-152`)
  and has no `include_subagents` option. The generic `activation.team_role: <any>` and the
  "`subagents: include` → judged on a declared role" row both need a **new** helper. That should be marked as new work
  in Task 3.3.
- The row "Unreadable role **or duty** → active" is wrong for duty. In a RESOLVED seat, an undeclared or unreadable
  duty is NOT_APPLICABLE (owner ruling D1, `src/utils/teamchat_seat.py:319-325`, `duty_gate` `:128-130`). Only
  UNRESOLVED arms.
- UNRESOLVED arises only for a session that has already been confirmed. Otherwise a probe with no answer reads as
  ABSENT (`teamchat_seat.py:822-844`). The table should say so.
- The Advisory and Guard columns are identical. That contradicts §3, which says `kind` "changes ... the seat-filter
  default (§6)". Either drop the claim or show the difference.
- §10 says the pre-filter is "one dictionary lookup". On a cache miss (every `resolve_ttl_seconds`), `resolve()` runs
  the `teamchat whoami` subprocess (`teamchat_seat.py:793-808`). Handlers already pay this today, but the budget line
  in Task 3.6 should count it.

### S7. The vendor path in self-install mode isn't defined

- In self-install, `DAEMON_DIR=$PROJECT_ROOT` (`scripts/upgrade.sh:1177-1179`).

- "Inside the daemon install" would then be `<repo>/plugins/`, which the root `/plugins/` ignore covers. But §4 and
  PLAN.md hard-code `.claude/hooks-daemon/plugins/<name>/`, which in self-install is a different directory, ignored
  instead by `.claude/.gitignore:9`.

- Both are git-safe:

  - self-install upgrade uses `checkout`, not `reset` (`upgrade.sh:1627-1629`);
  - unattended mode is refused in self-install (`:1183-1184`).

  The loader still needs one rule, `$DAEMON_DIR/plugins`, and the Task 3.4 upgrade test should cover both modes.

### S8. Rolling back to a pre-plugin daemon makes `plugins/` untracked

- The root `/plugins/` ignore lives in the daemon repository's `.gitignore`, so it is only present at tags that carry it.
- After a rollback or downgrade to an older tag, `plugins/` shows up in `status --untracked-files=normal`. The next
  unattended upgrade then refuses with "the daemon clone has uncommitted changes" (`upgrade.sh:1116-1123`). That
  blocks the upgrade.
- **Fix:** an exclusion in `.git/info/exclude` written by `plugins install`, which doesn't depend on the tag, or have
  the clean check skip `plugins/` explicitly.

### S9. `plugins install` inside install, upgrade and provision has no stated failure mode

- Task 3.4 runs `install` from the daemon's upgrade. A network fault, a deleted repository or a force-pushed branch
  whose locked commit is gone must not fail the upgrade.
- §4 says only that it never runs "on an event or at daemon start". It should add: failure inside upgrade is a warning
  and the plugin degrades.

## NIT

- **N1.** "Verifies the tree hash" (§4) and "HEAD and tree match the lock" (§11) are redundant: the commit SHA already
  fixes the tree. What matters is the clean check. That check respects the plugin's own `.gitignore`, so an ignored
  file dropped into `handlers/` would pass. Either load only git-tracked files, or check with `--ignored`.

- **N2.** `plugins require` takes a mandatory constraint. Composer's `require` without one writes `^<latest>`. Doing the
  same would give R3's "normally to the latest tag" a default.

- **N3.** §12 prior art is accurate in substance:

  - Composer: 2.2 `allow-plugins`, the lock `content-hash` over the relevant `composer.json` fields, and the VCS
    `source.reference`.
  - pre-commit: `autoupdate --freeze` and the mutable-rev warning.
  - asdf: `plugin update`, which defaults to the default branch and has no lock.
  - Go: MVS and `go.sum` with the checksum database.
  - Terraform: the lock with hashes, and signature verification at install.
  - VS Code: `engines.vscode`.
  - WordPress: "Tested up to" warns and never blocks.

  Two refinements:

  - Composer's `allow-plugins` is a second allowlist beyond `require`, for packages that execute code inside
    Composer. The mapping onto "named in `require`" is an analogy, not the same control.
  - WordPress alone already has the full pairing: "Requires at least" blocks activation, and "Tested up to" only
    warns. It is a closer precedent than VS Code plus WordPress.

- **N4.** Go's MVS is "the maximum of the stated minimums". "The lowest that satisfies everything" is the same thing,
  but it reads as if Go searches downward.

## Checked and fine

- **Root-anchored `/plugins/` against `upgrade.sh`, client mode:**

  - ignored files are absent from `status --porcelain --untracked-files=normal` (`:1118`);
  - `reset --hard` (`:1631`) and the snapshot restore's `git checkout` (`scripts/install/rollback.sh:321-323`) leave
    ignored files alone;
  - `rm -rf` at `:1649` targets only the nested `.claude/hooks-daemon/.claude/hooks-daemon`;
  - no top-level `plugins/` is tracked;
  - the project-side checks (`upgrade.sh:996`, `src/install/auto_upgrade.py:121`) use the project's `.gitignore`,
    where `.claude/hooks-daemon/` is already ignored.

  The anchor correctly avoids `src/claude_code_hooks_daemon/plugins/`.

- **R1 to R4, R6 to R8:** the Composer mapping (require, lock with commit, `install` vs `update`, `dev-<branch>`,
  content-hash, no solver) is faithful and "not fancy". Choosing a tag only among those whose `min_version` is no newer
  than the running daemon is the right reading of R4 and R5. Hot-path loading is once at start.

- **§11's threat statement** is honest: in-process code is not a boundary, and a reviewed malicious release is out of
  scope. The source-change refusal is real for an *existing* lock entry (see S5 for new names).

- **§13** keeping every seat guard built-in removes the original B2 risk for the teamchat plugin specifically.
