# Plan 00625: automatic upgrade standing approval and upgrade lock

**Status**: Complete (descoped)
**GitHub Issue**: #586 (carry-over of the open Phase 9, 10.x, canary and rollout work)
**Created**: 2026-11-19
**Owner**: joseph
**Priority**: Medium
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration

## Overview

The owner asked for a standing approval that lets an agent upgrade the hooks
daemon to the latest published release without a human trigger, and for an
upgrade lock so that when one checkout is mounted by several agents
(containers sharing the folder but not a PID namespace, plus the host)
exactly one upgrades.

## Owner Ruling: Progressive Rollout

Relayed by the coordinator, recorded verbatim, not verified by event id:

> "ah right - auto upgrade hooks daemon - yes lets get seats auto upgrading - but you can roll it out progressively"

What it means for this plan, and it replaces the earlier "on by default":

- `daemon-auto-upgrade` ships **off**, like every other standing
  authorisation. A project turns it on with one config line,
  `{id: daemon-auto-upgrade, enabled: true}`; only that exact value counts.
- The feature PR does NOT enable it anywhere. This repository lists it
  `enabled: false`.
- Rollout order, each step only after the previous one took at least one
  real unattended upgrade cleanly:
  1. this repository (the hooks daemon repo), as the canary, switched on in
     its own `.claude/hooks-daemon.yaml` in a separate step after the PR
     merges;
  2. fedora-desktop;
  3. lts-infra;
  4. the Ballicom repos.
- The canary is NOT this checkout. In self-install mode the version check
  never offers an unattended upgrade (confirmed by the independent review), so
  switching the entry on here does nothing. The canary is a client-mode seat
  of this repository (for example a `scripts/dummy-client-repo.sh` client)
  pinned at release N-1, with the release seat's key registered and
  committed in its signers file and the entry on,
  upgraded when release N publishes. It runs only after Phase 9 is wired;
  before that the entry is inert everywhere (next section).

## Release Signing Key (owner ruling and coordinator decision)

Relayed by the coordinator; owner rulings paraphrased, not quoted. Full
text: DESIGN.md ruling 2, R2.0 and its residual risks.

- Release tags are signed by the release seat's EXISTING SSH signing key, as
  `/release` tags in that seat today. No new key, no release-bot key, no
  environment or CI secret, no keyless or OIDC signing, no CI workflow that
  creates the tag.
- Which key, the open fact it waits on, and the tag-history evidence: see
  the Phase 9 preamble below and DESIGN.md R2.0.
- Accepted residual risk (the owner's position on Q25 and Q30): any process
  able to run the release flow's tag step on the release seat can sign, so a
  signature proves "made with the release seat's key", not "a human
  approved". Protecting the seat and its key is the root of trust.

## Inert Until Phase 9 (lead's decision, review blocker 2)

The independent review found no signature check on the unattended route:
`scripts/lib/release_tag_verify.sh` exists but nothing calls it, and the
skill shim fetches Layer 1 from GitHub `main`. So one `enabled: true` line
would have bought unsigned unattended installs. The lead decided (it only
makes the feature safer, so no owner call is needed):

- `daemon-auto-upgrade` is inert until Phase 9 is wired, whatever the config
  says. The switch is `UNATTENDED_SIGNATURE_GATE_WIRED` in
  `handlers/user_prompt_submit/standing_authorisations.py` (False). While it
  is False the handler injects no auto-upgrade text, and `check_eligibility`
  refuses with "unattended upgrades need release tag signature verification
  (Plan 00625 Phase 9), not yet built". A test pins this for every config
  spelling.
- `scripts/upgrade.sh --unattended` is refused too, by every route (the skill,
  by hand, from cron, with no config at all): Layer 1 carries its own constant
  `readonly _UNATTENDED_SIGNATURE_GATE_WIRED=0`, and while it is 0 an
  unattended run exits 5 (NEEDS-HUMAN, nothing changed) naming Phase 9, before
  any other check and before the lock. Attended runs are unaffected. Tests run
  the refusals behind it on a copy with only that line flipped, so there is no
  run-time switch.
- Both switches flip only in the change that makes the unattended route
  call `release_tag_verify.sh` and require the project's signers file (Tasks
  9.1 to 9.5 and 9.7), and that change must pass its own independent review.
- The lock, the Layer 1 refusals, the rollback and its halt file still land,
  and the lock protects every upgrade and sync now.

This extends the existing route rather than adding one: a new built-in
standing authorisation, the SessionStart `version_check` advisory as the
trigger, and an `--unattended` mode of `scripts/upgrade.sh` that only adds
refusals (lock, release in progress, dirty tree, MAJOR bump, `READ THIS FIRST`, a previously failed version) and rolls back on a failed health
check. One lock file on the shared filesystem is taken by every route that
moves the daemon clone (`upgrade.sh` and `provision.sh`).

All design decisions are in [DESIGN.md](DESIGN.md). Its section 11a holds the
six rulings settled under the owner's delegation, section 12 the threat model
and section 13 the tests that must exist. The target design installs
unattended only a release whose tag signature verifies against a key a human
added to the project. That check is Phase 9 and is not built yet, so until it
is the authorisation is inert (section above).

## Goals

- `daemon-auto-upgrade` standing authorisation, off by default, switched on
  per project by one config line (owner ruling above).
- `version_check` invites an unattended upgrade only when it is authorised and
  the local pre-check passes, and reports a recorded failure instead.
- `upgrade.sh --unattended` enforces every "never" in DESIGN.md section 4.
- One cross-namespace-safe upgrade lock (owner identity, heartbeat, takeover
  only when provably dead or expired) shared by `upgrade.sh` and
  `provision.sh`.
- Unattended rollback when the daemon does not start or validation fails.
- A failed or needs-human attempt is recorded and not retried until a newer
  release appears.

## Non-Goals

- Shipping a release-signing key, or taking one from a tag, a release or the
  repository host: a human registers the release seat's key per project
  (DESIGN.md ruling 2).
- Any signing route other than the release seat's own key (ruling above).
- Changing the attended upgrade route.
- Any new schedule, cron or hook that runs an upgrade by itself.
- Auto-upgrade of the daemon's own repository (self-install).
- Running a real upgrade against any checkout: tests use scratch repos and
  fake releases only.

## Tasks

**Descoped at close.** The plan closed on what shipped (PR #309, merge
`900cd4604`): the lock, the provision lock, the inert authorisation and the
rollback, with both signature-gate switches off so nothing is loosened. Every
task still unticked below (8.2, 8.3, 9.1-9.23, 10.1-10.4) and the rollout
moved to GitHub #586, which addresses them; the full task text stays here as
the design record.

### Phase 1: Design

- [x] ✅ **Task 1.1**: DESIGN.md: trigger, nevers, supply chain, lock, rollback, loop, self-install

### Phase 2: Standing authorisation

- [x] ✅ **Task 2.1**: tests then code: `daemon-auto-upgrade` id, per-entry default, shipped-default wording, opt-out
- [x] ✅ **Task 2.2**: this repo's config lists it `enabled: false`; example config and handler reference

### Phase 3: The upgrade lock and `--unattended` in Layer 1

- [x] ✅ **Task 3.1**: tests then code: lock acquire, heartbeat, stale rule, takeover, release in `upgrade.sh`
- [x] ✅ **Task 3.2**: tests then code: `--unattended` refusals, attempt record, `--lock-wait`

### Phase 4: Layer 2 and the gate

- [x] ✅ **Task 4.1**: gate verdict file carries `escalations=<n>`; unattended Layer 2 stops on it (exit 5)
- [x] ✅ **Task 4.2**: unattended rollback at Steps 15 and 16

### Phase 5: provision.sh takes the same lock

- [x] ✅ **Task 5.1**: replace the pid-only `lock.d` with the shared lock; lockstep test with `upgrade.sh`

### Phase 6: The trigger

- [x] ✅ **Task 6.1**: `install/auto_upgrade.py`: authorisation read, eligibility pre-check, attempt records
- [x] ✅ **Task 6.2**: `version_check` advisory wording for authorised, refused and recorded-failure cases

### Phase 7: Docs and release

- [x] ✅ **Task 7.1**: LLM-UPDATE.md section, skill `upgrade.md` pointer, `standing_authorisations` claude-md
- [x] ✅ **Task 7.2**: config-changes entry and release note (now `UNRELEASED/config-changes/v3.77.0.yaml` and release note `138`: v3.76.0 was tagged before this merged)

### Phase 8: Review and gate (coordinator)

- [x] ✅ **Task 8.1**: independent review of the branch (verdict FAIL; `subagent-reports/261119-p625-adversarial-review.md`)
- [x] ✅ **Task 8.1a**: review fixes F1 (takeover generations) and F2 (Layer 2 holds the lock as writer) `d7acda90a`; M10 (example config leaves the entry unlisted) `b4ea0fe4a`; F3 to F5 by the reviewer
- [x] ✅ **Task 8.1b**: the six open points settled by a fable sub-agent under the owner's delegation, with a threat model (DESIGN.md sections 11a, 12, 13; `subagent-reports/261119-fable-settle-and-threat-model.md`)
- [x] ✅ **Task 8.1c**: port onto current main (merge `aadb177b0`): seven conflicts resolved, the entry made default-off per the owner ruling, lock fixes re-verified (`subagent-reports/261201-p625-port-onto-main.md`)
- [ ] ⬜ **Task 8.3**: after Phase 9 is wired and released, run the canary: a client-mode seat pinned at release N-1 with the release seat's key (R2.0) registered and committed, and the entry on, upgraded unattended when release N publishes (not this self-install checkout). Waits on R2.0's open fact (the seat's key stable across rebuilds)
- [ ] ⬜ **Task 8.2**: fresh independent re-review of the finished branch against DESIGN.md sections 11a to 13; full QA gate; merge inert on green CI. Ruling 5 was accepted by the owner. The "owner shown ruling 1" gate moved, by the coordinator's decision (lts-ops, 2026-12-03), from this merge to the canary switch-on step (Task 8.3): the owner's rollout ruling already replaced ruling 1's default-on part, and with the entry shipped off and both compile-time switches off the merge loosens no guard. Ruling 1 is put to the owner as lts-ops Q27; the canary waits for their yes

### Phase 9: Build the rulings (requirement ids and test ids are DESIGN.md's)

Signing key (DESIGN.md R2.0): clients trust the release seat's configured
`user.signingkey` (coordinator decision, owner may overrule). No
fingerprint is final: tasks that register a key on a client (8.3, the use
of 9.9, the key step in 9.20) wait on one open fact, whether that key stays
the same across rebuilds of the seat (if not, the seat's launch is pinned
to one fixed key file, still the seat's own key). Releases before the
switch (v3.70.0 to v3.76.0, signed by two other keys) need not verify; the
switch and first registration are defined in R2.0.

Already built and kept: `scripts/lib/release_tag_verify.sh`, the owned-path
dirty check, the skill's ask-stop text.

- [ ] ⬜ **Task 9.1**: harden the verify lib before its first release: `command -p` ssh-keygen, git 2.34 minimum, replace objects off and git location variables unset, tag points at a commit whose `version.py` names it, no `cert-authority` line (R2.2; V3, V8, V9)
- [ ] ⬜ **Task 9.2**: signers file usable only when tracked and identical to `HEAD`; add it to the owned paths (R2.1, R5.1; V1, V2)
- [ ] ⬜ **Task 9.3**: `scripts/upgrade_unattended.sh`, the shim branch and Layer 1: verify, extract by commit id, byte comparison, verification repeated under the lock, target by commit id, refuse the redirecting variables, skip self-bootstrap, explicit VERSION (R3.1 to R3.3; V4, V5, V6, V10, V11)
- [ ] ⬜ **Task 9.4**: Layer 2 receives the verified commit id, refuses a mismatch and deploys by id (R3.4; V7)
- [ ] ⬜ **Task 9.5**: the entry enforces the opt-out, `disable_tags` and self-install through the installed Python pre-check, failing closed (R1.5; V12)
- [ ] ⬜ **Task 9.6**: soak period from a first-sighting record (R1.6; V13)
- [ ] ⬜ **Task 9.7**: `started` attempt record written by Layer 1 under the lock, after its last refusal (a dirty path or a held lock leaves none); `needs-human` record for a signature mismatch; halt file when the rollback fails (R1.7, R2.5, R6t.3; V14, V27)
- [ ] ⬜ **Task 9.8**: never-unattended fixes: release-state as a dangling symlink, MAJOR baseline from the clone and a stamp above it, strictly newer only (R1.3; V15, V16)
- [ ] ⬜ **Task 9.9**: `hooks-daemon release-signers add|list|remove` (R2.3, rotation per R2.5; V23). Building it is not blocked; registering a key on any client waits on R2.0's open fact (the release seat's key stable across rebuilds)
- [ ] ⬜ **Task 9.10**: built-in write guard on the signers path and denial of the key command to an agent's Bash (R2.4; V24)
- [ ] ⬜ **Task 9.11**: `Requires human` field on post-upgrade tasks and guides, read by the gate, required by the release checks; pending-human file reported by `version_check` (R4.1, R4.2; V17, V18)
- [ ] ⬜ **Task 9.12**: a commit script the skill calls, so the unattended commit takes only the owned paths, says it was automatic, never pushes; one owned-path list held equal by a test (R5.2, R5.3, R1.2; V19, V20)
- [ ] ⬜ **Task 9.13**: `check_eligibility` mirrors every refusal it can judge offline (no key, dirty owned path, soak, records, halt) so no doomed run is invited (R1.1, R5.4; V1, V21)
- [ ] ⬜ **Task 9.14**: once-only notice in both wordings; nothing injected without a key; the one-line injected text (R1.1, R1.2, ruling 6; V21)
- [ ] ⬜ **Task 9.15**: Plan 00223 amendment in the handler docstring, tests, handler reference and example config; only one default-on id (R1.4; V22). Superseded by the progressive-rollout ruling: the entry ships off, so there is no default-on id and no amendment to Plan 00223 Decision 3; the "shipped default" wording of 9.14 goes with it
- [ ] ⬜ **Task 9.16**: unattended reads upgrade material only from the verified commit; dependencies only from the lock file (R6t.1, R3.5; V30)
- [ ] ⬜ **Task 9.17**: lock paths must be regular files (R6t.2; V26); run `test_upgrade_lock.py` in full after the last `upgrade.sh` edit
- [ ] ⬜ **Task 9.18**: the `/release` procedure, which tags in the release seat as today, verifies the new tag against the full public key of the release seat's `user.signingkey` before publishing (R2.0, R2.7; V29)
- [ ] ⬜ **Task 9.19**: end-to-end tests with both real layers, a `breaking: true` manifest and a real rollback (V28); the `valid-before` probe (V25)
- [ ] ⬜ **Task 9.20**: docs: `CLAUDE/LLM-UPDATE.md` unattended section, release note `138`, `UNRELEASED/config-changes/v3.77.0.yaml` (or the next unreleased version), registering the release seat's key (its fingerprint and where clients get it, once R2.0's open fact is settled), the rotation procedure (R2.5), the revocation rules, and the accepted residual risk that a signature proves the seat, not a human approval
- [ ] ⬜ **Task 9.21**: the lock heartbeat (`upgrade.sh:345`) must check `_upgrade_lock_proc_is_ours`, not only pid liveness, so a pid namespace without a remounted `/proc` cannot let a long run's lock be taken over (Task 8.2 re-review, follow-up 2)
- [ ] ⬜ **Task 9.22**: pin `_UPGRADE_LOCK_HEARTBEAT_SECONDS` (`upgrade.sh:203`) instead of reading it from the environment, or allow an override only under tests (Task 8.2 re-review, follow-up 3)
- [ ] ⬜ **Task 9.23**: the release note says copies of `upgrade.sh` and `provision.sh` from before this release do not take the lock, so they can overlap a new run until every install is updated (Task 8.2 re-review, follow-up 6)

### Follow-ups from the independent review of the port (`3ebe0b318`)

Review: `untracked/agent-reports/auto/261201-191453-code-reviewer-ad8de0fef9ea926c6.md`
(an untracked file; its findings are restated here so they survive). The
review also classed each Phase 9 task:

- Before `UNATTENDED_SIGNATURE_GATE_WIRED` (Python) or Layer 1's
  `_UNATTENDED_SIGNATURE_GATE_WIRED` (`scripts/upgrade.sh`) may flip, together:
  Tasks 9.1 to 9.5 and 9.7.
  Without them, threats T2, T6, T9 and T13 stay open.

- Before the entry is enabled anywhere: Tasks 9.6 and 9.8 to 9.20.

- [ ] ⬜ **Task 10.1**: the skill shim curl-fetches Layer 1 from GitHub `main` and honours `HOOKS_DAEMON_UPGRADE_REF` (`skills/hooks-daemon/scripts/upgrade.sh`); the unattended branch must run only the verified tag's script (Task 9.3)

- [ ] ⬜ **Task 10.2**: the advisory handler reads the daemon's parsed config, where YAML 1.1 `yes`/`on` are True; only the pre-check is strict. Harmless while the entry is inert, but align it before the switch flips

- [ ] ⬜ **Task 10.3**: V28 end-to-end test with both real layers, a `breaking: true` manifest and a real rollback (Task 9.19), before the entry is enabled anywhere

- [ ] ⬜ **Task 10.4**: full QA gate, the owner shown rulings 1 and 5, and a passing re-review (Task 8.2)

## Success Criteria

The unticked criteria below belong to the descoped signed-unattended work and
moved with it to GitHub #586.

- [ ] Every refusal in DESIGN.md section 4 has a test that fails without it
- [ ] Two concurrent lock takers in a test: exactly one wins; a foreign-namespace holder with a fresh heartbeat is never taken over; an expired one is
- [ ] Every test in DESIGN.md section 13 exists and was seen failing first
- [ ] With no key in the project, no unattended run changes anything, in every test fixture that omits the key
- [ ] Targeted tests and the full QA gate pass (the gate is run by the coordinator)
- [x] Release note `138` and the `v3.77.0` config-changes entry in `CLAUDE/UPGRADES/UNRELEASED/`, the pending-release holding area (the release-bound consequences of this plan; the descoped work adds none)
- [ ] Rollout: each project in the owner's order took one real unattended upgrade cleanly before the next is switched on

## Delivery & Milestones

- Design: DESIGN.md (`81b2c3f5e`)
- Authorisation and trigger: `705575c82`, `012061950`, `ea3c4799c`, `f9459d11d`
- Gate and Layer 2: `853e87009`, `adeb815c9`
- Lock and Layer 1: `ff8431cfd`, `b30fcc757`; provision lock and takeover fix: `e8f2bb710`
- Docs and release: `bd6a05d27`, `7fe5b9645`, `825c7d135`
- Phase reports: `subagent-reports/261119-p625-*.md`
- Merged inert: PR #309, merge `900cd4604`.
- Closed Complete (descoped) in the WIP clear-down; the rest is GitHub #586.
