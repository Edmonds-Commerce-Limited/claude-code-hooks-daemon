# Plan 00658 design review (independent, read-only)

Reviewed: `DESIGN.md` and `PLAN.md` of Plan 00658 against the tree on branch `plan/plugin-system-design`.
Paths below are relative to `src/claude_code_hooks_daemon/` unless they start with `scripts/`, `CLAUDE/` or `.`.

## Verdict

**Revise before the owner rules.** The overall shape (manifest packages, load once at start, first party in the
repository, third party pinned by commit, namespaced names, degraded-health load failure) fits how the daemon runs
today, and the brief's points are all addressed. The recommendation of A is reasonable. Two mechanisms are
specified in a way that would not work as written: precedence (§7) and the seat wrapper (§6). Several smaller
contradictions also need fixing before Phase 2.

The §2 citations I checked hold: `chain.py:71-76` (sort key), `chain.py:542-564` (duplicate name logged, both kept),
`plugins/loader.py:337-344` (RuntimeError fail-fast), `config/models.py:570-623` (PluginConfig), the controller load
order at `daemon/controller.py:378-404`, the project-handler clash and skip paths at `controller.py:906-917`, the
`UNATTENDED_SIGNATURE_GATE_WIRED = False` flag (`handlers/user_prompt_submit/standing_authorisations.py:107`) and the
payload keys at `constants/protocol.py:61-68`.

## BLOCKER

### B1. §7 "a plugin cannot relax a built-in guard's verdict, since chain semantics already let any deny win" is false

- `core/chain.py:1170-1177` ends the chain on any restrictive result (DENY, ASK or DEFER) from a terminal
  handler when `collect_all` is off. ASK and DEFER are restrictive (`chain.py:66-68`). The design keeps priority
  author-chosen with no origin tier (§7). So a plugin handler at priority 1 that returns a terminal ASK ends the
  chain before a built-in DENY runs, and the built-in deny becomes an ask. That is a relaxation.
- On PermissionRequest the chain is built with `allow_is_final=True` (`core/router.py:24`, `:101`;
  `chain.py:1176`). There, a terminal ALLOW from an early plugin handler approves the request, and no built-in
  handler after it runs.
- A third-party package controls its own priority and `terminal` flag, so this is a trust-model hole, not just an
  ordering quirk.
- **Fix:** for plugin-origin handlers, the loader must clamp the decisions that can end the chain. Either force
  `terminal=False` for ALLOW, ASK and DEFER (only DENY may end a chain), or impose a priority floor so that no
  plugin handler runs before the built-in SAFETY guards on that event. Then restate §7 honestly. Also add to §7
  that every item on the "what a plugin cannot do" list binds only through config. In-process Python can
  monkeypatch built-ins, read protected files and change the router, so for third-party code the list cannot be
  enforced (see S1).

### B2. §6's generic seat wrapper cannot call `team_role_gate` as described

- `role_gate` needs the team that the ACTION concerns (`utils/team_role_gate.py:64-72`). With `team=""` it
  returns ROLE_UNKNOWN on the main thread (`:94-95`). A router-level wrapper has no action team. So every
  main-thread session in any team, workers included, would come out ROLE_UNKNOWN. §6 says ROLE_UNKNOWN means
  "armed" for a guard package, which puts coordinator guards on worker seats. That is the opposite of the seat
  scoping the brief asks for.
- The gate is also main-thread-only by default (`:89-90`). The moved guard family relies on
  `include_subagents=True`, as in `handlers/pre_tool_use/host_seat_lane_guard.py:195` and
  `human_approval_check.py:468`, `:525`. A blanket wrapper would silently drop the sub-agent arm.
- The handlers proposed for moving already gate themselves (`handlers/session_start/coordinator_conduct.py:90`,
  `handlers/stop/owner_wait_stop_guard.py:574-580`). The wrapper would be a second gate with different semantics.
- **Fix:** define `activation` as a coarse, per-session PRE-FILTER, built on the "any held team" helpers
  (`coordinator_advisory_armed`, `duty_gate`, `team_role_gate.py:117-156`). Spell out what ROLE_UNKNOWN and
  UNRESOLVED mean for an advisory package and for a guard package, and what a sub-agent gets. Keep each guard's own
  per-action gate as the authority. `any_team: true` is used in §6 but never defined.

## SHOULD-FIX

01. **S1. The third-party threat model is not stated.**
    - Neither `pinned` nor `signed` changes what loaded code can do (it runs in-process; DESIGN §4 line 97 admits
      this). Say plainly that the trust model protects against upstream tampering, not against a malicious author.
    - The lock (`.claude/hooks-daemon-plugins.lock`), the cache and `plugins.trusted_keys` are all agent-writable
      working-tree files. The daemon loads the working-tree lock at restart, before any review of the diff, so
      "trust is the review of the lock diff" (§4) does not hold until commit. That matches today's exposure through
      project handlers, but the design should say so. Consider adding the lock and the cache to
      `write_protected_paths`.
    - Out-of-process execution for third-party packages is the one route to real isolation, and it is not
      considered as an option or a future step.
02. **S2. `rule_prefix` contradicts the migration.**
    - §3 (lines 62-63) has the loader refuse a rule ID without the package prefix (for example `R-TC-`).
    - §10 step 2 (line 233) says moved handlers keep their rule IDs, such as `R-STOP-OWNER-WAIT-UNBUMPED`
      (`constants/rule_ids.py:291`). The first-party package would be refused.
    - Prefix uniqueness across packages is also unchecked: two third-party packages can claim the same prefix.
03. **S3. Moving `owner_wait_stop_guard` contradicts §10's own "Not protection" argument.**
    - §10 keeps `human_approval_check` built-in because an opt-in plugin would silently weaken a guard that is on
      for every coordinator seat today. `owner_wait_stop_guard` is in the same position. It is a coordinator stop
      guard that denies (`handlers/stop/owner_wait_stop_guard.py:295`, `:743-745`).
    - It is also coupled to core: `handlers/stop/auto_continue_stop.py:107-108` and `:844-853` read its deny out of
      the transcript, and `utils/owner_wait_check.py`, `utils/owner_wait_bus.py`, `utils/stand_in_cron.py:227` and
      `utils/wind_down.py:23` are shared with it.
    - Its `HandlerID` and rule constants live in `constants/handlers.py` and `constants/rule_ids.py`, and its
      defaults in `daemon/init_config.py`. Either keep it built-in under the same rule, or give a reasoned exception
      and list the core seams the move must cut.
04. **S4. The cache location collides with upgrade.**
    - `.claude/hooks-daemon/plugins-cache/` sits inside the daemon clone. Unattended upgrade refuses a clone that has
      untracked files (`scripts/upgrade.sh:1116-1123`, `status --porcelain --untracked-files=normal`), and upgrade
      `reset --hard`s that directory (`scripts/upgrade.sh:1631`).
    - Put the cache under a gitignored path, for example the clone's `untracked/` (`.gitignore:205`), or outside the
      clone.
05. **S5. Fingerprint claims (§9) are presented as existing fact.**
    - `compute_config_fingerprint` hashes only the `Config` model dump (`daemon/source_fingerprint.py:122-137`). It
      does not cover a separate lock file unless the lock is folded into `Config`.
    - The source fingerprint covers the daemon package plus the project-handlers directory
      (`source_fingerprint.py:112-119`, `controller.py:413-415`). A first-party `plugins/<name>/` at the repository
      root, or a third-party cache, is outside both, so a package edit would never show as stale. Mark both as new
      work under Task 3.1 or 3.4.
06. **S6. Where first-party packages live is ambiguous.**
    - "under `plugins/<name>/`" (§4) is either the repository root or the package's `src/.../plugins/`.
    - The latter is already the loader's Python package (`plugins/loader.py`), so the names clash.
    - The former is outside the installed package root that `daemon_package_root()` fingerprints.
07. **S7. Config shape.**
    - `plugins.<name>` sits beside `packages`, `paths`, `plugins` (and presumably `trust` and `trusted_keys`) in a
      model with `extra="allow"` (`config/models.py:637`).
    - A package called `paths` or `trust` collides with those keys, and a misspelled package name is silently
      accepted.
    - Nest the options under the package entry, or under `plugins.config.<name>`, with `extra="forbid"`.
08. **S8. No plugin API contract.**
    - Package handlers will import daemon internals: `Handler`, `team_role_gate`, `teamchat_seat` and the config
      models. `requires_daemon` alone does not say what is stable.
    - Name the supported import surface, and put a test on it, before inviting third parties.
09. **S9. Register-time plumbing is understated.**
    - `register_all` walks only the built-in handlers directory (`handlers/registry.py:690-697`).
    - It derives config keys from `HandlerID` constants and warns on fallback (`registry.py:1082-1109`).
    - "Through `register_all`'s config pass" (§5, §9) therefore needs a refactor into a reusable per-handler pass.
    - Namespaced `pkg:handler` names also have to flow through `depends_on`, `shares_options_with`
      (`core/handler.py` `__init__`), CLI arguments and config-key derivation.
10. **S10. Fail-fast for a `guard` or `required` package takes down every built-in guard.**
    - The cache is per machine and populated only by `sync`. On a fresh checkout or machine, a third-party guard
      package fails to load, so the whole daemon refuses to start (§8 row 2).
    - Weigh per-package fail-closed (deny that package's matched events with a clear reason) against whole-daemon
      refusal, at least for third-party packages.
11. **S11. Stale citation.**
    - Plan 00625 is Complete (descoped). Its Phase 9 carry-over is GitHub issue #586
      (`CLAUDE/Plan/Completed/00625-.../PLAN.md:3-4`).
    - §4, PLAN Task 2.4 and Task 3.4 should name #586, or whichever plan now owns it, not "Plan 00625 Phase 9".

## NIT

- **N1.** §6 says to route seat-scoped `get_claude_md()` to SessionStart. The existing mechanism for team-only
  guidance is `TeamOnlyGuidance`, which is project-wide but gated on declared teams (`utils/teamchat_seat.py:896-937`).
  The design should say why it replaces that rather than reusing it. The rule IDs must still reach `explain-rule`
  and the hot-rules and enforced lists.
- **N2.** `explain-rule` and `explain-handler` load plugins through `PluginLoader.load_from_plugins_config`
  (`rule_explain/lookup.py:116-224`). Packages need a lookup path that verifies the lock and cache, so "needs no new
  surface" (§3) is slightly optimistic.
- **N3.** Option B critique:
  - `R-PIP-NON-PYPI-INDEX` blocks non-PyPI indexes, not PyPI, so "trust falls to an index the guards distrust" is
    overstated.
  - B could pin `git+URL@sha` with `--require-hashes`, which matches A's pinning.
  - A also shares the interpreter and `sys.modules` with the daemon, so the isolation difference is only
    dependency-pin conflicts plus reinstall on upgrade.
  - The ranking A > B still holds, but the argument should be even-handed.
- **N4.** The brief's "docs" point is thin. It does not say whether a package may ship skills, agents or
  `.claude/rules` assets, which `_sync_agent_assets` handles for the core.
- **N5.** §10 step 4 (default subscription) reopens Task 2.2 inside the migration steps. Label it conditional on
  that ruling.
