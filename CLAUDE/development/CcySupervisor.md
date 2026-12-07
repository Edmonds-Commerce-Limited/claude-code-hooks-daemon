# The ccy supervisor — the edit-to-live contract

Canonical home for how an edit to `.claude/ccy/claude-supervise.py` reaches the
running session, and how to verify it did.

**An edit to the supervisor does not take effect in the live session the moment
you save it**, and treating it as if it does is how a change gets "verified"
against the *old* code and a real bug slips through.

## Why this document is here and not in `.claude/ccy/`

The contract used to live at `.claude/ccy/CLAUDE.md`. That file **cannot be
tracked**: ccy's startup security gate refuses to launch when it finds any file
in `.claude/ccy/` tracked by git, and its prescribed remediation is a history
rewrite plus a force push. `.claude/ccy/.gitignore` records the decision in its
own comment, and the full defect report for the ccy maintainers is kept at
`untracked/fedora-desktop-ccy-CLAUDE-bug.md`.

An untracked canonical home is a dead link in every fresh clone and every new
worktree, which is exactly where a reader most needs it. So the contract lives
here, in the tracked agent tree, and the ccy directory keeps whatever local
copy that machine's install mounts.

## Why an edit is not immediately live

Every injection decision (`/compact`, `continue`, `/goal`, `/model`) runs in a
**`--worker` subprocess**, not in the long-lived PTY host that owns the `claude`
process (the two-tier design from Plan 00164 Phase 4). The host hot-reloads that
subprocess — swapping in new code **without a full Claude Code session restart**
— but only when it notices the file changed. (There is no `/effort` family:
the supervisor injects no effort of any kind — see below.)

**Since Plan 00317 this includes typed-command RECOGNITION, not just the
decision.** Parsing what the human typed (`/compact`) runs in the
`--worker` subprocess, fed by a bounded raw-input tap the host forwards each
tick, rather than in the never-reloading host. If you are editing
`HumanInputLine`, the fix ships live the moment the worker reloads — same rule
as below, no session restart, no host change needed.
`CLAUDE/Plan/Completed/00317-supervisor-host-thin-shim/AUDIT.md` audits what
stays host-side and why: mainly primitives that must act on a byte before it
reaches the child, such as the Ctrl+C double-press swallow, which cannot
round-trip to the worker without adding forwarding latency.

**`/model` is deliberately absent from that list** (Plan 00328). The supervisor
does not recognise a human's model command at all — not the typed form, not the
picker. The auto-restore arms on the daemon's `.model-downgrade` signal, which
carries Claude Code's OWN record of a safety substitution, so a model the human
picks is respected because it produces no such record. Do not re-add keystroke
recognition to reach the restore: the picker types no text, so the inference has
no safe setting.

**`/compact` recognition from keystrokes is exact, and stays exact** (Plan
00399). A `/compact` reached by typing `/comp` and pressing Tab is expanded
inside Claude Code's input box and forwards no bytes that spell it, so the
keystroke match never fires. That compaction is recognised instead from the
daemon's `<session>.compacting` record, which `compaction_signal` writes at
PreCompact with an `origin` (`human`, `supervisor` or `auto`), and the resume
line in `decision.log` names it: `compaction detected (human /compact)`. Do not
widen the keystroke match to prefixes: a false recognition parks the machine in
a human-owned AWAIT for the whole await timeout, during which no band compacts.
The record fires at compaction START, so a Tab-completed `/compact` QUEUED
behind a streaming turn is still unseen until it runs, and the supervisor may
type its own `/compact` in that window.

## How the reload is noticed, and the two ways it silently is not

Noticing is **content-hash based, with an mtime pre-check** (`reload_if_stale` →
`compute_source_hash`, re-checked every `_WORKER_RELOAD_CHECK_SECONDS` ≈ 5s on
each tick). Two consequences bite in practice:

1. **A bare `touch` does nothing.** mtime advances but the content hash is
   unchanged, so no reload fires. You cannot "poke" the worker awake.
2. **A redeploy that preserves mtime** (`cp -p`, `rsync -a`, some installers)
   can change the *content* without advancing mtime, so the mtime pre-check
   skips the hash and the reload silently never happens — leaving a stale
   worker.

There is also a session-history trap: a worker spawned at time *T* is running
the code that was **on disk at *T***, which may predate a later commit. A
`git log` commit time is not a deploy time — do not infer the running worker's
code from git history. Inspect the process, not the log.

## The rule: verify the reload, do not assume it

After editing the supervisor, **confirm the worker actually reloaded before you
test behaviour**:

```bash
ps -eo pid,lstart,args | grep 'claude-supervise.py --worker' | grep -v grep
```

A **new pid / start-time** (later than your edit) means the new code is live. If
it has not changed, force a clean restart of just the worker — the PTY and the
child are untouched:

```bash
kill <worker-pid>   # the host's dead-worker path respawns a fresh worker from
                    # current on-disk code on the next tick, and logs
                    # `worker died ... -> respawned` to decision.log
```

Kill it **once**. Since Plan 00361 the host treats a second death on the same
source fingerprint as a crash loop: it logs `worker crash-looping` once and
holds further respawns to a backoff (`_WORKER_CRASH_BACKOFF_SECONDS`) until the
file's content changes, deciding in-process meanwhile. That is also what happens
while an in-tree edit leaves the file in a state that cannot run: check
`decision.log` for `worker died` / `worker crash-looping` / `worker recovered`,
and the worker error log for the dated, fingerprinted
`worker crashed (source <hash>)` record.

Then re-run the `ps` check and confirm the pid changed. **Never restart the
whole ccy session** — which would drop the live `claude` process — merely to
reload the worker. That is exactly what the two-tier split exists to avoid.

## The usage pause: one compact, then silence

Plan 00479 Task 4.5. When a session crosses its usage ceiling the daemon pauses
it rather than ending it: one resume cron replaces every other cron, and the
session wakes at the window reset. The supervisor's part is the rule below; it
is the ONE place that rule lives.

**The record.** The daemon records the pause as `<session>.usage-paused` in the
same `context-sidecar` directory as every other signal (suffix deliberately not
`.json`). Its fields are `session_id`, `paused_at`, `resume_at` (epoch seconds),
`window` (`five_hour` or `seven_day`), `used_percentage`, `ceiling` and a short
`reason`. The writer, reader, clearer and the validity rule are
`src/claude_code_hooks_daemon/utils/usage_pause.py`; the supervisor cannot import
that package, so `load_usage_pause` in `.claude/ccy/claude-supervise.py` keeps
its own copy, and `tests/unit/supervise/test_usage_pause.py` pins the two
together. A record counts only for an own session, never future-dated, and only
until `resume_at` plus an hour of grace, so a gate that died without clearing it
cannot hold a session silent for ever. An unreadable record is no pause.

**The rule**, applied by `_usage_pause_outcome` ahead of the state machine and
every injection family while a live record exists for an own session:

1. Once the session has stopped (`idle` and `work_idle`, with an empty input
   box), type exactly ONE `/compact`. Its instruction names the resume time in
   UTC and tells the session to do nothing further until the resume cron fires.
   It is not the `continue` compact. The decision is latched per pause
   (`pause_compacted_for`, keyed by `paused_at`), so a pause compacts once; a
   later pause compacts again.
2. Inject nothing else. No `continue` (the compaction signal that the compact
   itself produces is left to expire), no `/goal` or `/goal clear`, no model
   restore, flag-cleaning compact, standing-authorisation reminder, session-actions
   directive or operator-signal line. Any of them would wake a session whose
   whole purpose is to stay quiet until the cron.
3. A compaction wait already in flight is dropped (`AWAIT_COMPACTING` to
   `MONITOR`) and the compact waits a tick, so the host's stale-compact guard
   cannot swallow the latch.
4. When the record is cleared or expires, the latch is forgotten and the
   supervisor behaves normally again. The lift is logged once.

Every decision is written to `decision.log` the usual way: the compact as a
`would-compact` line naming the pause and resume time, the waiting, the held
state and the lift as deduped `noop:` lines, and a compact held back by a
non-empty input box as the usual `injection deferred` line.

**Known limits.** The latch lives in the worker's machine. The PTY host adopts
the worker's state through `import_state`, and a host that predates this change
ignores the new key, so a worker that is reloaded or crashes MID-PAUSE forgets
that it has compacted and types one more compact. A compact that was pasted but
not submitted is not followed up with the bare Enter that the ordinary compact
gets, because that follow-up belongs to the machine this rule bypasses. Both
cost one wasted compact at worst, never a nudge.

Ship it like any other supervisor change: the worker hot-reload below, verified
by the `ps` check, never a session restart.

## Session modes: a BLOCKED session gets no work-driving prompt

What the modes are, from the operator's side: [SessionModes.md](../SessionModes.md).
This section owns the supervisor's implementation of the gate.

Plan 00501 Phase 5. The daemon writes one `<stem>.session-modes` file per
session in the same `context-sidecar` directory (the registry is
`src/claude_code_hooks_daemon/core/session_mode_registry.py`; the stem rule is
`utils/session_signal_paths.session_stem`). `load_session_modes` in
`.claude/ccy/claude-supervise.py` keeps its own copy of the format, and
`tests/unit/supervise/test_session_modes_gate.py` pins every field name, closed
value set, the blocked labels and the stem rule to the daemon's, and reads files
the daemon's own registry wrote. Only the files named for the supervisor's own
sessions are opened; a foreign session's file is never judged.

**The gate.** While a live `blocked` entry exists (label `awaiting-human` for
reason `declared`, `goal-blocked` for `goal-loop`), `decide_once` skips, each as
a deduped `noop:` line naming the label:

- the post-compact `continue` (Ruling 07): `noop: post-compact continue skipped: session BLOCKED (awaiting-human)`. The machine has already latched the compaction as
  handled, so the skip is not retried, and the compaction signal is left to
  expire;
- the goal (`goal injection skipped: ...`). The `.goal-intent` signal is
  withheld, not consumed, and ages out on its own TTL;
- the standing-authorisation reminder and the session-actions directive.

`/compact` itself, the ESC flush, the model restore, operator and plugin
notices and the cron-reconcile prompt are unchanged. Focus alone does not close
this gate. The usage pause runs ahead of all of it and still decides its own
ticks.

**The goal clear under BLOCKED** (Task 5.2). Because the goal is skipped, a
pending `.goal-clear` wins the tick instead of waiting behind it, and
`_MAX_GOAL_CLEAR_INJECTIONS` does not refuse it: that cap guards against
unrelated clears, and the clear of a blocked loop is the one that must land
(spike 0.3 saw the cap reached). A higher ceiling,
`_MAX_BLOCKED_GOAL_CLEAR_INJECTIONS` (three times the cap), still bounds BLOCKED
clears, so a trigger whose delete keeps failing (`_consume_signal` logs each
failure as a `warning:` line) is not retyped every idle tick for its whole TTL;
past it the tick logs `noop: goal clear ceiling reached while BLOCKED`. The clear still waits for `can_inject` and an
empty own line, and needs no busy-session rule: it already types into a running
turn and takes effect at once.

**An unreadable or malformed file closes the gate.** Unlike the other signal
readers this one does not fail open. A file that cannot be read back as the
daemon's record (not JSON, wrong `version`, a field missing or extra, a value
outside its closed set, a session id that does not match the file name) is
treated as BLOCKED for the skips above, `decision.log` gets
`noop: session-modes file unreadable, work-driving prompts withheld: <file>: <error>`, and every tick it persists posts a status-line WARNING. The reasoning:
the bad file may be the BLOCKED entry the gate exists to honour, and withholding
a prompt costs a turn the human can restart, where typing into a blocked loop
is exactly what the mode stops. The cap exemption above is NOT granted on an
unreadable file, because it is earned only by a confirmed BLOCKED entry. The
daemon renames a malformed file `*.corrupt` when it next loads its registry.
A wrongly-typed value (a list or object where a string belongs) is the same
named error, never an exception out of the tick. A corrupt file therefore keeps
the session BLOCKED until the daemon renames it aside on that next registry
load; a human prompt does not clear it, and the status-line WARNING is how it
is seen.

**Edit-to-live.** All of this is WORKER code (`decide_once` and the reader), so
it ships by the worker hot reload; no ccy relaunch. The host's in-process
fallback (`_poll_once`) runs the host's own copy of `decide_once`, so until the
next relaunch a tick decided there while the worker is silent does not apply
the gate.

## The focus hold: nothing is typed while focus may be off the main prompt

**Off by default. Set `CCY_FOCUS_HOLD=1` in the ccy environment to turn it
on.** Any other value, or no value, leaves the model parsing keys and never
holding. Keystrokes cannot tell a history recall (Up, then Enter at the main
prompt) from panel navigation, and only Esc ends a hold. So live, one recall
latched a hold that deferred every send for 946 minutes while the main thread
plainly had focus. The hold stays opt-in until focus can be read from a
signal other than keys (see Known limits).

Plan 00537 (issue #125). The supervisor cannot see the screen. Text it types
while a sub-agent's panel row is selected, or while that sub-agent's transcript
is open, goes to that sub-agent. Its Enter then opens the selected row, and its
Esc deselects instead of interrupting. The ONE place this rule lives is
`MainFocusModel` in `.claude/ccy/claude-supervise.py`, and
`tests/unit/supervise/test_main_focus_hold.py` pins it.

**How the hold latches and clears.** The model reads the human's own keys from
the same forwarded stdin as `HumanInputLine`, which it leaves unchanged: an Up
arrow still counts as box content there. The rules fail toward holding:

- A bare Up or Down arrow latches the hold. This covers CSI or SS3 with no
  parameters, but not inside a bracketed paste. A history recall looks the same,
  so it latches too.
- Enter while latched keeps the hold, because it may have opened a transcript.
- Only a bare Esc clears it: an ESC that no CSI, SS3 or string introducer
  follows within the same read, and no Meta-chord byte either.
- An ESC followed by a printable byte, CR or DEL is an Alt/Meta chord. A
  terminal sends Alt+b as `ESC b`, and Claude Code reads that as Meta-b, not
  Esc, so the chord keeps the hold.
- A sequence still open when a read ends never reinterprets the next read.
  An open string sequence is dropped. An open ESC, `ESC [` or `ESC O` stays
  pending, and any hold stays in place until it resolves:
  - a lone ESC followed by a Meta-chord byte (other than `[` or `O`) was that
    chord and keeps the hold. A lone ESC followed by anything else but `[` or
    `O` was a bare Esc. Either way the rest of the new read is parsed fresh;
  - otherwise the carried bytes and the new read are parsed together as the
    sequence they form, so a split arrow latches, a split paste marker opens a
    paste, and a split non-arrow sequence neither latches nor releases;
  - a lone ESC with no further byte within `_FOCUS_ESC_SETTLE_SECONDS` (0.5 s)
    becomes a bare Esc. The host tick does this only while no stdin byte is
    waiting, because a read's timestamp is when the host read it, not when the
    byte arrived. A pending `ESC [` / `ESC O` prefix never settles bare.
- Ctrl-C, Ctrl-U, Enter and child output never clear it.

The hold is host-side, like `input_line_abandoned`, so a worker restart keeps
it.

**What is held.** Every send. `TickFacts.main_focus_confirmed` is ANDed into
`can_inject`, which holds every family that already waits on it, including the
ESC interrupt, the resubmit and every dry-run marker. The sends that bypass
`can_inject` are gated explicitly:

- the manual model switch;
- the abandoned-box flush. Its gate sits ahead of the one-shot
  `_abandoned_box_handled`, so a held flush is not spent.
- the usage-pause compact. `_usage_pause_outcome` bypasses `can_inject` and
  applies its own copy of it (idle, work idle, empty box), so the focus gate
  is added inside that function.
- the restart coordinator's `/exit`;
- a payload the worker decided before the hold latched. `_apply_decision`
  re-reads the host model at apply time.

A held send is deferred and retried, never queued. A held `/exit` leaves no
pending restart, no own line, no abandon count and no cooldown. A test pins
the `_perform_injection(` call sites to the gated set.

**What the human sees.** Every held tick posts a WARNING status-line banner
("supervisor holding: focus may be on a sub-agent; press Esc to return to the
main thread"). It is posted at WARNING because an INFO write yields to a live
warning. `decision.log` gets an `injection deferred: main-thread focus unconfirmed` line naming the family and the latch reason, at most once per
family per minute, and again at each escalation step.

**The options.**

- `CCY_FOCUS_HOLD=1` enables the hold. It is read when the host starts.
- `CCY_FOCUS_HOLD_ESCALATE_SECONDS="<first>,<second>"` (default `300,900`).
  Past the first bound the banner turns louder and names the minutes held. Past
  the second, the log line also names the bytes that latched the hold. Any
  value other than `0 < first < second` keeps the default.

While the hold is enabled, escalation never resumes typing: only the human's Esc
ends a hold.

**Edit-to-live: this one needs a ccy relaunch.** The model and the
`TickFacts` it fills are HOST code, and the host never hot-reloads. A reloaded
worker running under an older host receives no `main_focus_confirmed` key, and
reads that as confirmed. Behaviour is then unchanged until the next ccy
relaunch: holding with no host model would stop every send, with no Esc able to
end it. The same applies to the opt-in: a host started before it keeps holding
until relaunched. After relaunching with `CCY_FOCUS_HOLD=1`, verify the hold:

1. Press Up at an idle prompt while a send is due.
2. Confirm the banner appears and `decision.log` shows the deferred line.
3. Press Esc and confirm the send goes out on the next tick.

**The screen check (Plan 00538).** No signal outside the rendered screen says
which thread is viewed, so with `CCY_FOCUS_HOLD=1` the keystroke latch is only
a trigger and the screen decides. This is host code: relaunch ccy to pick it
up.

- The host keeps a bounded copy (256 KiB) of the child's raw output. The hot
  path is a copy, with nothing parsed. Overflow drops from the front, and an
  ED 2/3 or alternate-screen switch inside a read discards everything before
  it, so a replay starts clean.
- With no latch, nothing is rendered and nothing holds. With a latch,
  `InputActivity.effective_focus_hold` spawns `hooks-screen` (a Rust binary,
  `screen/src/main.rs`, built by `bash screen/build.sh` to
  `untracked/screen-build/`, target triple from the host architecture via
  `screen_target_triple`; an unsupported architecture skips that candidate and
  the fail-open note names it) with a 200 ms timeout. It feeds the buffer plus
  the terminal size and reads one word. The render is rate-limited to once a
  second and skipped while no new output arrived.
- Only `transcript` and `panel-selected` hold. `main`, `unknown`, a missing
  binary, a timeout, a non-zero exit and an unreadable word all release the
  latch (FAIL OPEN). A failure is logged once per distinct reason. The built-in
  marker table is empty until real captures exist, so every screen reads
  `unknown` and nothing holds yet.
- The renderer is the vendored `vt100` crate (owner ruling, Plan 00538), chosen
  because terminal emulation is a correctness problem and a hand-written
  emulator got cases wrong. The crates live in `screen/vendor/` (inventory and
  licenses in `screen/VENDORED.md`); `screen/build.sh` builds offline and locked
  with cargo, so no network is touched. This relaxes the zero-crates rule for
  `screen/` only: the relay stays std-only plain rustc. The marker classifier,
  CLI and exit codes are ours and sit behind a two-method `Screen` boundary.
- Binary lookup: `CCY_HOOKS_SCREEN`, then `untracked/bin/hooks-screen`, then
  the built path.
- Operator install (client seat): the release publishes the binary.
  `.github/workflows/release-assets.yml` builds `hooks-screen-<triple>` for
  x86_64 and aarch64 musl, smoke-tests `--dump`, and uploads each with
  `SHA256SUMS` and provenance. Run
  `gh release download vX.Y.Z --pattern 'hooks-screen-<triple>' --pattern SHA256SUMS`,
  verify with `sha256sum -c` against only that file's line, install it as
  `<project>/untracked/bin/hooks-screen` with mode 0755, then relaunch ccy. The
  lookup order is `$CCY_HOOKS_SCREEN`, `untracked/bin/hooks-screen`, then
  `untracked/screen-build/hooks-screen-<triple>`
  (`resolve_screen_binary` in `.claude/ccy/claude-supervise.py`). A missing
  binary currently fails open and is logged once per reason in `decision.log`;
  whether it surfaces anywhere else is unverified. Plan 00638 automates the
  install and surfaces the miss.
- `CCY_SCREEN_CAPTURE=1` (with `CCY_FOCUS_HOLD=1`) writes each render's raw
  buffer, `--dump` rendering and verdict to `untracked/supervise/screen-capture/`
  (newest 20 kept). Open a sub-agent transcript once with it on to give the
  next slice real markers.
- `hooks-screen --dump` prints the rows; `--markers FILE` swaps the marker
  table (`<verdict> any|first:N|last:N <needle>` per line). Tests:
  `tests/unit/screen/`, `tests/unit/supervise/test_screen_focus_check.py`.

**Known limits.**

- A history-recall Up in a session with no panel holds until Esc. That is why
  the hold is off by default. The daemon's live sub-agent count was rejected as
  a second way to clear the hold, because it can under-report a started agent
  (Plan 00537 JOURNAL, Task 2.1). A candidate signal not yet built is a main
  session `UserPromptSubmit` recorded after the latch. It would prove that the
  Enter submitted at the main prompt and did not open a transcript.
- Whether Esc also closes an OPEN transcript was not verified live. If it does
  not, an Esc pressed in that state releases the hold early.
- An Esc that ends its read, with a letter typed before the next host tick
  settles it, reads as a Meta chord and keeps the hold. The read time cannot
  tell this apart from a split `ESC b`, so the model holds, and the banner asks
  for one more Esc.

## Idle compaction at a context tier (Plan 00603)

Supplements Claude Code's own `idleCompaction` (about an hour idle, one-hour
prompt cache, 200k-token default threshold; the daemon's optimal-config check
and SessionStart sync keep it on). When the session has been in a TRUE idle for
the settle period (default 600 s) and the sidecar's context tier is at or above
`CCY_IDLE_COMPACT_TIER` (default `orange`), the supervisor injects ONE armed
`/compact` and then the existing post-compaction `continue`. The tier is the
daemon's own classification (`context_tiers.py`), so the gate follows the window
size: orange starts at 30% of a 1M window and 51% of a 200k one. Setting
`CCY_IDLE_COMPACT_PCT` replaces the tier gate with a plain percentage. The RED and
CRITICAL tiers and the status-line colours are untouched. The one place this
lives is `CompactStateMachine.idle_compact_due` and the idle-compaction block in
`decide_once` in `.claude/ccy/claude-supervise.py`.

| Variable                            | Default   | Meaning                                                                             |
| ----------------------------------- | --------- | ----------------------------------------------------------------------------------- |
| `CCY_IDLE_COMPACT`                  | `dry-run` | `off`, `dry-run` (log only, nothing typed) or `on`; anything else is `off`          |
| `CCY_IDLE_COMPACT_TIER`             | `orange`  | `yellow`, `orange` or `red`; that tier or higher counts; anything else is `orange`  |
| `CCY_IDLE_COMPACT_PCT`              | unset     | a percentage, exclusive of 0 and 100, that REPLACES the tier gate; invalid is unset |
| `CCY_IDLE_COMPACT_SETTLE_SECONDS`   | `600`     | how long the true idle must hold unbroken                                           |
| `CCY_IDLE_COMPACT_COOLDOWN_SECONDS` | `1800`    | after ANY compaction (this feature's, RED's, a human's)                             |
| `CCY_IDLE_COMPACT_MIN_TOKENS`       | `100000`  | absolute floor: `pct * window_size`, so a small window is left alone                |

A bad number falls back to its default. `dry-run` (and the supervisor's own
dry-run, i.e. no `--arm`) writes a `would idle-compact` line to `decision.log`
and starts the cooldown, so the firing rate and the context at each firing can
be read before arming.

**True idle** is every one of: the host's screen read shows the main prompt (not
a transcript or a selected panel row) and its bottom rows name no background
task, sub-agent, shell, monitor or running turn; the input box is empty and the
focus hold is clear (`can_inject`); the child has been quiet (`work_idle`); Claude Code's own records say idle (below); no
compaction signal, goal or other injection is pending; the sidecar is fresh,
not compacting, and the session is not BLOCKED; and all of that has held for
the settle period, tracked by `note_true_idle` (any break restarts it). An
unknown sidecar tier (an older sidecar, or one this script does not rank)
never fires.

**Pending work goes first** (`_idle_compact_yields_to`). The standing-auth
reminder, the session-actions directive and the cron-expiry reconcile prompt
sit BELOW idle compaction in `decide_once`. On a tick where the compaction is
due and any of them has work (an in-scope fresh signal, or the cron watchdog
wanting to prompt with injections left), the compaction waits and that family
goes. A cron tick Claude Code itself delivers turns the session busy (its
`status`, the footer, `work_idle`), which restarts the settle clock; one that
comes due while a compaction runs is queued by Claude Code and delivered after.

**What can and cannot be detected.** The context sidecar carries `pct`,
`window_size` and `tier` only; no sidecar field or daemon file reports a
running background task or sub-agent. Two sources are combined, and either one
saying "not idle" vetoes (research: `CLAUDE/Plan/00604-claude-code-internal-state-research/RESEARCH.md`):

1. **Claude Code's own records, read by the worker** (`session_internal_idle`;
   same container, stdlib only). All three must hold: the `status` in
   `~/.claude/sessions/<pid>.json` for this session id, with a live pid, is
   `idle` (the one documented signal, via `claude agents --json`); every
   `projects/*/<session>/subagents/*.meta.json` has `"finished": true`; every
   `/tmp/claude-<uid>/*/<session>/tasks/b*.output` ends with
   `[exited with code N]`. A missing or unreadable status record, an
   unparseable file or an empty session id is NOT idle; an absent sub-agent or
   task directory means nothing was started. The last two are internal and were
   seen on Claude Code 2.1.322 only, so a layout change makes the feature go
   quiet, never fire. Not verified: that `status` returns to `idle` only when
   nothing is left running (monitors, crons), and that a task killed by
   TaskStop still gets its exit line (an untrailered file reads as running,
   which is the safe error). The pid is the one in the file, matched by session
   id, so it does not depend on the ccy child pid being the `claude` pid.
2. **The rendered screen, read by the host** (`hooks-screen --dump`, bottom five
   non-blank rows, matched against `_SCREEN_BUSY_FOOTER`). A best-effort word
   list, deliberately broad; every doubt (no binary, a timeout, an empty
   rendering, any word but `main`) reads as not idle. Without the
   `hooks-screen` binary the feature never fires.

A cron tick or sub-agent output that wakes the session resets the settle clock
through `work_idle`. The supervisor's own empty-input and quiet-output gates
still apply and are the only part that sees the input box.

**Reload.** The decision runs in the worker and hot-reloads. The screen read
(`true_idle` on `TickFacts`) is host-side, so it takes effect on the next ccy
relaunch; a worker newer than its host receives `true_idle` False and does
nothing.

## Compaction before a usage limit (Plan 00479 Task 9.3)

The daemon writes `compact_before_limit` (`window`, `used_percent`, `resets_at`)
into the context sidecar when a usage window is at its pre-limit threshold and
the context is large. The supervisor injects ONE plain `/compact` that
continues the work (the pause compact, by contrast, says to wait).

- **A decision is an attempt; confirmation spends the window.** Deciding a
  pre-limit `/compact` only counts an attempt for its (session, window, reset)
  key. The window is recorded done (`pre_limit_compacted_for`, per session, plus
  `pre-limit-compact.<digest>.json` beside the decision log so a supervisor
  restart keeps it) only when the daemon's `.compacting` signal arrives out of
  that AWAIT episode. A lost injection (focus hold or host suppression at apply
  time, a failed PTY write, an AWAIT give-up) leaves the window open and is
  retried, up to `_PRE_LIMIT_MAX_ATTEMPTS` (2) per key, then latched with a
  "given up" log line. A new reset gets a fresh budget. Dry-run changes
  nothing, so arming later in the window still fires. A `resets_at` already in
  the past parses as no record, and done files whose window has reset are
  reaped. An absent or malformed field reads as no record.
- **Safe point**: the red band's settled gate (`work_idle`, Plan 00152), an
  empty input box, and no tool call, sub-agent or background task (`true_idle`
  and Claude Code's own records). No Plan 00603 ten-minute settle. Until then
  the tick logs `compaction before the limit deferred (<window> window at N% (resets ...)): <why>`,
  which also names the cooldown and the injection cap; a deferral is not spent.
- **Yields to queued reminders, boundedly**: like idle compaction it waits for
  a queued standing-auth, session-actions or cron-reconcile prompt (they are
  TTL-bounded and a compaction would swallow them), but only for
  `_PRE_LIMIT_MAX_YIELD_SECONDS` (120). This one races a usage limit and,
  without a `hosts:` ceiling, no usage pause backstops it.
- **Never stacked**: a band compaction due, one in flight, or the compaction
  cooldown wins; a live usage pause returns first and owns the compaction.
- Dry-run logs "would compact before the limit" and types nothing.
- **Status-line marker (Task 9.5).** While a compaction is due, the usage
  segment ends with `⏳ compact 7d 98%` (or `⏳ compact 5h ~12m` when the
  projection tripped it). The usage indicator computes it from the same pure
  `pre_limit_compaction_due` as the sidecar, so the marker works even where the
  sidecar handler is off, and `status-line-explained` describes it.
- **The spawn cutoff is daemon-only (Task 7.1).** At 97% of either window by
  default (`usage_spawn_cutoff`, the same default as compaction, below any
  ceiling), the `usage_spawn_cutoff` handler denies new main-thread sub-agents,
  workflows and background Bash, and the segment shows `🧵 no spawns 7d 98%` before any
  `⏳ compact` marker. The supervisor reads nothing for it and injects nothing.

**Reload.** Decision and state live in the worker and hot-reload; verify the
reload per the rules above. Needs the daemon's `compact_before_limit` field
(Task 9.2) to do anything.

## The rate-limit dialog: answer it, then resume after the reset (Plan 00523)

When Claude Code hits a usage limit it shows a `What do you want to do?` menu.
Left alone, the session sits on it. The supervisor answers it with
`Stop and wait for limit to reset`. After the reset time it sends one
bot-prefixed `continue`. All of this lives in `_rate_limit_dialog_step`,
`_rate_limit_resume_step` and `_rate_limit_prefill_blocks` in
`.claude/ccy/claude-supervise.py`.

| Variable                | Default | Meaning                                                                                     |
| ----------------------- | ------- | ------------------------------------------------------------------------------------------- |
| `CCY_RATE_LIMIT_DIALOG` | on      | `off`, `0`, `false` or `no` disable the answer and the resume; any other value leaves it on |

**What the screen must show.** The decision reads the host's
`TickFacts.screen_dump`: the bottom 40 rows of `hooks-screen --dump`. The host
sends it only when the screen check exists, the switch is on, and output has
been quiet for 2 s; otherwise the field is `""` and the feature does nothing.
The recogniser is strict: it needs the title, exactly one pointer, numbered
rows, the target label, and a `You've hit your ... limit` row above the title.
Anything less is left alone. A screen that only looks like the dialog is logged
as a near miss by a sha256 prefix and its row count. Its text is never logged
or saved, because the screen may show secrets.

**Answering.** The supervisor presses one arrow per tick. It presses Enter only
when the pointer has stayed on the target row for two ticks with the same
rendering. It also needs an idle session, an empty box, confirmed main focus
and 3 s of quiet output. Keys are capped per occurrence and per reset window. A
reset window is answered once. If the human presses any key except a terminal
focus or mouse report, the window is left to them. That includes keys pressed
before the supervisor first sees the dialog: the host sends a dump only after
2 s of quiet, so a latch (`_RATE_LIMIT_KEYS_SINCE_DUMP`) remembers keys since
the last dialog-free dump (a near miss does not count as dialog-free). A dialog
first seen with keys pending opens as
`abandoned`. While the dialog is on the screen it decides the whole tick, so
nothing else is typed into it.

**The host re-checks at apply time** (`_rate_limit_host_veto`). Pending
stdin or pending child output vetoes every rate-limit send. An Enter is also
vetoed unless the dump the host shipped shows the pointer on the target row. A
veto takes back the phase the worker recorded for an Enter, a clear or the
continue, so the next tick decides afresh: a dialog still shown is answered
again within the caps, one closed some other way leaves no pending resume, and
a vetoed continue is sent on a later tick. A vetoed arrow only spends its
key-cap slot. Three refinements (Plan 00523 F1-F4):

- An Enter the host's focus model holds (`_rate_limit_host_held`) is taken back
  the same way, so a never-typed Enter does not leave `answered` behind.
- Enters taken back (vetoed or held) are counted per window; after
  `_RATE_LIMIT_TAKEBACK_CAP` (2) the dialog is left alone, once, with a status
  line notice. The host writes the count and `resume_vetoed_at`, so these
  three refinements need a ccy relaunch, not just the worker reload.
- Output within 5 s of a vetoed resume send is the redraw that caused the
  veto, so it does not open the post-reset re-check (which would abandon an
  empty box at its deadline): the send is retried.

The sweep of old state files keeps an open dialog's taken-over or key-capped
state, as the load does, but only while that state's Claude process still runs
(a session quit with the dialog open ages out like any other).

**Armed state.** `rate_limit_session_status` gives one line (`ARMED`, `dry-run`,
`INERT` when no hooks-screen binary resolves by the usual lookup, or `OFF` with
the `CCY_RATE_LIMIT_DIALOG` key). It is in the startup banner and the second
decision-log line of the session (after `supervisor active`), for Plan 00632's
readiness check.

**The resume.** Once the dialog is answered, Claude Code leaves `continue`
pre-filled in the box. After `reset + 120 s` the supervisor clears it with
backspaces (at most two tries) and then sends its own `continue`. It does this
only when the session is idle and
settled, the box is visible and no busy footer is shown. The reset time is the
one STORED when the dialog was answered. If no reset time was parsed, no
continue is ever sent. A parsed reset counts only when it lies between 300 s in
the past and 8 days ahead (a weekly limit plus a day). An impossible date, a
past date, or one further ahead counts as unparsed.

If output appears after the reset, the supervisor re-checks for at most
`_RATE_LIMIT_RECHECK_SECONDS` (600 s). The output may be an idle redraw or the
session moving on. Once the screen settles:

- a box that still shows the pre-fill proves nothing was submitted, so the
  resume goes ahead;
- an empty box is ambiguous, because the human may already have continued. The
  supervisor waits, and abandons the window at the deadline.

Claude Code's dim suggestion in an empty box (`Try "…"`, straight or curly
quotes, and nothing else on the row) counts as an empty box in the resume step
only. Any other text in the box abandons the window. Both rules are guesses
about live screens that nobody has checked.

The resume needs the same gates as every other prompt. It does not run under a
usage pause, while the session is BLOCKED, or while the supervisor's own line
is unconfirmed. Once the continue is sent, the phase is `done`, so the resume
happens once per window.

**Nothing else is typed onto the pre-fill.** The host's `input_line_empty`
counts typed keys only, so it cannot see Claude Code's pre-fill.
`_rate_limit_prefill_blocks` folds into `can_inject` and into the usage-pause
`/compact`. It blocks every family while a resume is pending (phase `answered`
or `cleared`). This holds from the Enter onward, while the dialog is still
closing, and even when no screen is sent. In a later phase (`done` or
`abandoned`) it blocks only while the screen still shows the pre-fill. A model
restore therefore waits until after the continue.

**State.** The state file is
`supervise-rate-limit-dialog.<child_pid>-<start_ticks>.json` in the status
directory. The start ticks are field 22 of `/proc/<pid>/stat`, so a reused pid
does not inherit another session's state. An unreadable start time turns the
feature off for the tick. A state older than the child is ignored. One left a
day past its window (its stored reset, else when it opened) is ignored too.
A state in `answered` or `cleared` expires then even while its dialog still
counts as open; any other open state (taken over, key-capped) holds while its
dialog shows. A state file is swept once its
stored window is more than 48 h past, never on its mtime, because an answered
state waiting for a weekly reset is not rewritten; only a file with no
readable window falls back to its mtime.

**Building the binary and relaunching.** The worker hot-reloads the decision
code. The screen read is HOST code, however, so it takes effect only on the
next ccy relaunch. Until then the worker receives `screen_dump=""` and the
feature stays inert. The host also needs the `hooks-screen` binary, built
without competing for the CPU:

```bash
nice -n 19 bash screen/build.sh
```

**Known limits.**

- The in-process fallback (`_poll_once`, used while the worker is down) is
  sent no dump, so the dialog is not answered then.
- The screen fixtures in `tests/unit/supervise/test_rate_limit_dialog.py` were
  reconstructed from Claude Code 2.1.330 strings, not captured live. Nothing
  has been verified against a real dialog. A near miss is logged only by its
  hash, so a real capture (Plan 00523 Task 1.1) must be taken by hand.
- An answered dialog still counted as on screen a day past its reset (dumps
  stopped after the Enter) is read as a new window if it shows again.
- An Enter held by the host's focus model never reaches the veto, so it keeps
  `answered` even if the dialog then closes some other way.
- Claude Code has its own auto-continue. Whether choosing Stop leaves it armed
  is unknown. If it does, the supervisor's `continue` could duplicate Claude
  Code's own.

## Own-session identity: the child's process tree

Sessions in one checkout share one `context-sidecar/` directory, so the
supervisor acts only on sidecars and signals whose session id is its own
(`cached_own_session_ids(child_pid)`). A session id is its own only if it is in
the environ of the Claude child the PTY host forked, or of a descendant of that
child by `/proc/<pid>/stat` ppid (Plan 00551, issue #138). Processes outside
that tree are never read, so the rule holds in a private container, on a host,
and under a shared PID namespace alike. The comm field of a stat line is parsed
from the LAST `)`, so a process name holding spaces or parentheses cannot forge
a parent.

- **How the pid reaches the worker.** The worker starts before the host forks
  Claude, so it cannot ride the worker's argv. The host sends it on every tick
  as `TickFacts.child_pid`; the worker's `WorkerChildPid` keeps the last one
  sent, and the plugins' `api.session_id()` reads the same record.
- **Fail safe.** A child that has exited, a re-parented worker, or no `/proc`
  gives the empty set, and the empty set acts on nothing. There is no fallback
  to a scan of every process.
- **The union cache is per child.** Ids learned under one child pid accumulate
  (Plan 00182 throttles the rescan), and a different child pid starts a fresh
  set.
- **Hot reload under an older host.** A host started before `child_pid`
  existed sends none, and it is not reloaded with the worker. Until a pid is
  sent, the reloaded worker takes the own set from every descendant of the host
  (its parent) except its own subtree: everything there was started by this
  supervisor. No single child is picked, because the host can have children
  beside Claude (a pingbus seat, for one), and Claude's own environ may lack the
  id while its tool shells and hooks carry it. The host's own environ is not
  read. A host of pid 1 (the worker was re-parented after the host died) gives
  the empty set. A ccy relaunch replaces the older host and ends this case.

## Supported Python and the launcher

**Supported Python: 3.11 or later** — the canonical statement is
[Supported Python](../LLM-INSTALL.md#supported-python); the floor is
`requires-python` in `pyproject.toml`.

The supervisor runs on the container's system `python3`, which can be older (RHEL
9 ships 3.9). Newer syntax fails when Python PARSES `claude-supervise.py`, so a
version check inside it can never run. A shell launcher therefore sits in front:
`.claude/ccy/claude-supervise` (no extension, POSIX `sh`, deployed with the
supervisor). `ccy.env` points `CCY_CLAUDE_WRAPPER` at it; ccy runs
`<wrapper> claude <args>`, so the launcher receives
`[supervisor flags] -- <claude argv...>`.

The contract:

1. Interpreter, first that reports Python 3.11 or later: `$CCY_PYTHON`, then
   `python3.14`, `python3.13`, `python3.12`, `python3.11`, `python3`.
2. Found: `exec <python> claude-supervise.py "$@"`, every argument unchanged. The
   `--worker` subprocess starts from `sys.executable`, so it uses the same Python.
3. None found, or `claude-supervise.py` missing: a multi-line warning on stderr
   (the version found, the 3.11 requirement, that supervision is OFF, how to fix
   it), held for `CCY_UNSUPPORTED_PYTHON_PAUSE` seconds (default 5) on an
   interactive terminal, then `exec` of everything after the first `--`, i.e.
   `claude` unsupervised. Claude Code always opens.
4. No `--` in the arguments: exit 2, as the supervisor does.

`MIN_MAJOR` / `MIN_MINOR` in the launcher must equal `requires-python`; a test
pins them. An upgrade repoints a `ccy.env` that still execs the bare script at the
launcher (`wrapper_migrated`), and `ccy_supervisor_integrity` warns about one that
does not yet.

## Plugins: extending the supervisor without forking it

Plan 00487. A launcher that needs one more behaviour (a maximum session age, a
deadline message) writes a **plugin** instead of asking for a feature that is
really its own. The contract below is the whole API; nothing in the daemon
knows about any particular plugin.

### Naming a plugin

Plugins are named explicitly on the supervisor's own command line, before
`--`. Nothing is found by scanning a directory.

```text
claude-supervise.py --arm --plugin <name>=<worker.py> [--plugin <name>=<worker.py> ...] -- claude ...
```

- `<name>` matches `[a-z][a-z0-9_-]{0,31}`. `<worker.py>` is an absolute path.
- Plugins are asked in the order the flags appear.
- `--disable-plugin <name>` keeps a named plugin off. The host passes it on
  EVERY worker start (see "The failure path"), and a launcher may pass it too.
- `--plugin-host` (a host half run between `fork` and `exec`) and the in-container
  `Restart` result are **not implemented**. The API reserves room for them
  (Plan 00487 Tasks 1.4 and 1.5); a plugin cannot use them yet.

Each file must be a regular file (a symlink is refused), owned by the
supervisor's uid or root, with neither the file nor its directory group- or
world-writable. The host vets the file and **never imports it**; the `--worker`
subprocess re-vets it immediately before importing. A refusal only skips that
plugin: the session always starts.

### The worker half

The file is stdlib-only and defines:

```python
PLUGIN_API = 1                         # the MAJOR version; a mismatch is a load failure

def create_worker_half(api):           # returns an object with the members below
    ...

class WorkerHalf:
    name: str                          # must equal the --plugin name
    version: str
    def on_start(self) -> None: ...
    def on_idle(self, tick) -> "api.ExitForRestart | api.Notify | None": ...
```

`api` gives the factory:

| Member                         | Meaning                                                                                   |
| ------------------------------ | ----------------------------------------------------------------------------------------- |
| `api.api_version`              | `(major, minor)`. Minor versions only ever ADD optional members.                          |
| `api.state_dir`                | A private `0700` directory for this plugin, under `.claude/ccy/state/plugins/<name>/`.    |
| `api.session_id()`             | The supervisor's own session id when exactly one is known, else `None`.                   |
| `api.status(text, level, ttl)` | A transient status-line message (`"info"` or `"warning"`, `ttl` clamped to 1-60 seconds). |
| `api.audit(message)`           | One `decision.log` line, `plugin <name>: <message>`, sanitised to one printable line.     |
| `api.ExitForRestart(reason)`   | A result `on_idle` may return: end the session for a relaunch (see "Exit for restart").   |
| `api.Notify(kind, minutes)`    | A result `on_idle` may return: ask for a fixed session notice (see "Session notices").    |
| `api.RESTART_SOON`             | `Notify` kind `"restart-soon"`; `minutes` is required, an `int` from 1 to 240.            |
| `api.DEADLINE_REACHED`         | `Notify` kind `"deadline-reached"`; takes no `minutes`.                                   |

`tick` is `IdleTick(now, session_id)`.

**When the hooks run.** `on_start()` runs once each time the worker process
starts, and a worker hot reload starts it again, so it must be idempotent; keep
anything that has to survive in `state_dir`. `on_idle(tick)` runs ONLY at the
very end of the `decide_once` cascade, after every built-in family including the
session-actions directive, and only when all of these hold: nothing else claimed
the tick (no payload, decision `NOOP`), no compaction signal is pending, the
machine is in `MONITOR`, the session is idle with an empty input box
(`can_inject`) and the supervisor has no unconfirmed line of its own in the box.
A plugin therefore never races a compaction, a `continue` or any other injection.

**Plugin code never runs in the PTY host.** When the worker is silent or dead the
host's in-process fallback (`_poll_once`) decides with the built-in families
only: no plugin is imported, started or asked there, whether the silence lasts one
tick or the rest of the process. Plugins resume on their own when a worker answers
again. The host never imports a plugin file either; it only vets it. (A plugin that
holds the GIL, or leaks a thread, in the host would take the session with it, which
is exactly what the worker split exists to prevent.)

**Plugins never type.** The only effects a plugin has on the session are an exit
request and a `Notify` request, and the host validates both. Only fixed supervisor
templates reach the chat.

### The worker's reply channel is private

The worker's stdin and stdout are the tick and reply pipes to the PTY host, and
plugin code runs in that process. Before any plugin is loaded the worker
(`_isolate_worker_channels`) duplicates the real stdin and stdout to private
streams, points fd 0 at `/dev/null`, and points fd 1 and `sys.stdout` at the
worker error log (`untracked/claude-supervise-worker.err.log`). Anything a plugin
prints, writes to `sys.stdout` or writes to file descriptor 1 therefore lands in
that log, can never be parsed as a reply, and cannot steal a tick from stdin. The
host's decode of a reply is also total: any exception while parsing a worker reply
is a bad reply (the tick falls back to the host's own decision), never an exception
in the PTY loop.

### Hook budgets

Every hook call runs on a thread with a short budget well inside the host's
2-second worker read timeout: `_PLUGIN_HOOK_BUDGET_SECONDS` (0.5) per hook,
`_PLUGIN_TICK_BUDGET_SECONDS` (1.0) for all plugins in one tick, and
`_PLUGIN_LOAD_BUDGET_SECONDS` (1.0) for importing a file. A plugin the tick
budget leaves no time for is simply not asked that tick; it is not a failure.

### Session notices

`on_idle` may return `api.Notify(api.RESTART_SOON, minutes)` or
`api.Notify(api.DEADLINE_REACHED)`. The plugin supplies **no text**: only the closed
kind and, for `RESTART_SOON`, an integer from 1 to `_NOTIFY_MINUTES_MAX` (240)
cross from the plugin; anything else (an unknown kind, a missing, `bool`, `float`
or out-of-range `minutes`, `minutes` on a deadline notice, a property that hangs)
is a `bad-result` or `overrun` failure like any other. The value is read inside
the hook's time budget.

The supervisor renders the line from its own templates
(`render_session_notice`), marks it as machine-generated, and types it at the same
idle choke point and under the same gates as the plugin-failure notice (after it,
ahead of the model-switch family; never over a non-empty box, a busy session or an
unconfirmed own line). `Decision.WOULD_SESSION_NOTICE` is the decision; a dry run
types a marked demonstration. A notice is **rate-limited per kind**
(`_NOTIFY_MIN_INTERVAL_SECONDS`: 600 s for `restart-soon`, 1800 s for
`deadline-reached`), so a plugin may return the same `Notify` on every idle tick
and be typed once per interval. Each Notify kind also has a **per-process lifetime
cap** (`_NOTIFY_MAX_PER_PROCESS`: 12 for `restart-soon`, 6 for `deadline-reached`);
past it further requests of that kind are dropped and the cap is logged once. The
plugin is not asked while a notice is waiting to be typed.

> 🤖 [ccy-supervisor] session notice — machine-generated, NOT a human instruction: this session will be restarted in about 25 minutes. Finish the current unit of work, commit and push, and note where you are; the conversation resumes automatically after the restart.

> 🤖 [ccy-supervisor] session notice — machine-generated, NOT a human instruction: this session's time limit has been reached. Finish the current unit of work, commit, push, write a hand-off note, then stop.

**The RESTARTED notice** is supervisor-owned (no plugin involved). When a plugin's
`ExitForRestart` ends a session, the supervisor leaves a second, separate file
`.claude/ccy/state/restarted.json` (mode `0600`, same directory as the request
file) holding `{"session_id": ..., "requested_at": ...}`. The launcher removes
`restart-request.json` before it relaunches; it does **not** touch
`restarted.json`. The next supervisor consumes the marker **once**, at start, only
when its child argv is a resume (`--resume <id>`, `--resume=<id>` or `-r <id>`) of
exactly that session id and the marker is under a day old; a marker for another
session is left alone, and a garbled or stale one is removed. It then runs
`<child> --version` (bounded to 3 seconds, no shell, first token validated against
a version pattern) and types, once, at the first idle point:

> 🤖 [ccy-supervisor] session notice — machine-generated, NOT a human instruction: this session was restarted and is now on version 2.1.99. Carry on with the work.

When the version cannot be read, the wording is "is now on the installed version".
Nothing on this path can stop the session starting: any failure just means no
notice.

### Exit for restart

Claude Code is baked into the ccy image, so only a relaunch of the container
picks up a new version. `on_idle` returning `api.ExitForRestart(reason)` asks for
that. `reason` is short, logged only, and never typed into the chat. The host:

1. **refuses** (a deduplicated `noop:` line in `decision.log`, nothing typed)
   unless `cached_own_session_ids(child_pid)` (see "Own-session identity")
   holds exactly one id. That set only ever
   grows, so a `/clear` or a resumed conversation that introduced a second id
   makes every later request refuse until the supervisor is relaunched;
2. writes the **restart-pending record** (below), then types `/exit` through
   the ordinary injection path and tracks it as an unconfirmed own line;
3. **holds every other injection** until the child exits, for at most
   `_RESTART_EXIT_WAIT_SECONDS` (30). A child that ignores `/exit` is
   abandoned: the hold is released, a line is logged, and the session carries
   on. The hold is the only thing that delays a compaction, so a compaction is
   never delayed beyond that bound. The still-owned `/exit` line then follows the
   ordinary own-line rule, so it can still be submitted late, in which case the
   session simply ends;
4. once the child has exited, writes `restart-request.json` (and the separate
   `restarted.json` marker, see "Session notices") and exits with
   **`EXIT_STATUS_RESTART_REQUESTED` (75, EX_TEMPFAIL)**.

**An abandoned request is not re-made straight away.** After an abandon the same
ask is ignored for `_RESTART_RETRY_COOLDOWN_SECONDS` (600), and a plugin whose
requests have been abandoned `_RESTART_MAX_ABANDONED` (3) times in one process is
disabled through the uniform failure path (kind `exit-stuck`, the worker restarted
without it, one fixed-template notice).

In dry-run mode nothing is typed and the request is only logged.

**The request file** is `.claude/ccy/state/restart-request.json` (override the
directory with `CCY_SUPERVISOR_STATE_DIR`), mode `0600`, written atomically:

```json
{"session_id": "<id>", "reason": "<short text>", "plugin": "<name>", "requested_at": 1790000000.0}
```

The launcher must act on status 75 **only when this file is present and
fresh** (check `requested_at`), relaunch with `--resume <session_id>`, and
delete the file once it has read it. A genuine child exit status of 75 with no
file is not a request. If the file cannot be written, the supervisor exits with
the child's own status instead, because the launcher could not act on 75.

**The restart-pending record** lets the child's own SessionEnd hooks tell a
scheduled restart from a genuine exit. Claude Code runs SessionEnd hooks while
it exits, so the hooks run before the request file above exists. The record is
`.claude/ccy/state/restart-pending.json`, in the same directory as the request
file. It is written with mode `0600` and atomically (temp file + rename):

```json
{"session_id": "<id>", "plugin": "<name>", "reason": "<short text>", "requested_at": 1790000000.0, "deadline": 1790000035.0}
```

- **Written** after every refusal has been checked and before `/exit` is typed.
  A refused request leaves no record. That includes dry-run, cooldown, the
  abandon cap, an ambiguous session id, an already-pending request (whose own
  record stands) and a focus hold (Plan 00537). If the record cannot be written,
  the failure is logged and the restart goes ahead; only the signal is lost.
- **Removed** when typing `/exit` raises (the error is re-raised), when the
  request is abandoned, once the child has exited, and when the supervisor
  leaves by an exception before reaching that point. The resumed session keeps
  the same session id, so a leftover record would mislabel a later genuine
  exit. A crash or `SIGKILL` that runs no cleanup can still leave the file;
  the wall-clock `deadline` is the backstop that makes it stale.
- **`deadline`** is wall-clock seconds: `requested_at` +
  `_RESTART_EXIT_WAIT_SECONDS` (30) + `_RESTART_PENDING_DEADLINE_MARGIN_SECONDS`
  (5). It stays valid for at least as long as the supervisor holds the request.
- **The path reaches the child** as `CCY_SUPERVISOR_RESTART_PENDING`. It is
  exported at spawn whether or not the file exists, and only in the child, so
  the supervisor's own environment is unchanged.

**Reader contract.** A hook treats its session as restarting **only when all
three hold**: the file named by `CCY_SUPERVISOR_RESTART_PENDING` exists, its
`session_id` is the hook's own session id, and `deadline` has not passed.
Anything else is a genuine exit: an unset variable, a missing or unparseable
file, another session's id, or an expired deadline. A reader may also require
the SessionEnd `reason` to be `prompt_input_exit` or `other`. A human `/clear`
inside the pending window would otherwise read as a restart.

### The failure path

A plugin must never block the supervisor or the session. Every failure takes the
same four steps:

1. **Detect.** The failure kinds are a closed set: `load` (a refusal, with a
   closed reason such as `api-mismatch`, `import-error` or
   `group-or-world-writable`), `exception`, `overrun` (a hook past its budget),
   `bad-result` (anything `on_idle` returned other than `None`, an
   `ExitForRestart` with a plain `str` reason, or a valid `Notify`), `wedge` (the
   worker stopped answering inside a hook) and `exit-stuck` (its exit-for-restart
   requests kept being abandoned).

2. **Disable** for the rest of the supervisor process. The host keeps the
   disabled set and passes `--disable-plugin <name>` on every worker start
   (`PolicyWorker` re-reads its extra argv each time), so a hot reload cannot
   bring the plugin back.

3. **Recover.** An exception or a bad result needs nothing more. An overrun
   leaves a thread possibly still running plugin code, so the host restarts the
   worker without the plugin. A wedge is found by the host's read timeout: before
   each hook the worker writes an atomic marker, `supervise/plugin-in-hook.<host pid>.json`, naming the plugin and the hook, and the host reads it when a tick
   goes unanswered. A marker older than the hook's budget plus a short grace is
   only a SUSPECT, because a worker the kernel has not scheduled (a host at load
   55 to 105 on 22 CPUs stalls a process for longer than 0.75 s) shows the same
   marker. The culprit is named only when the SAME marker (plugin, hook, start
   time) is seen at two consecutive silent ticks (`_PLUGIN_WEDGE_STRIKES`) with
   no CPU progress by the worker between them (the host reads
   `/proc/<worker pid>/stat`; `PluginHost.set_worker_cpu_source`). A marker that
   cleared, a different marker or CPU progress starts the count again. The
   culprit is then disabled and the worker restarted without it BEFORE the tick
   falls back to the in-process decision, so the plugin that just wedged the
   worker is not run again in the host. The same class of defect (a wall-clock
   budget judged without regard to host load) is why a disable is not final:

   **Re-enabling.** A plugin disabled for `exception`, `bad-result`, `overrun` or
   `wedge` is re-enabled at the next worker restart after the one the failure
   caused, or after `CCY_PLUGIN_REENABLE_CLEAN_TICKS` (default 120) ticks the
   worker answered with no plugin failure; the host restarts the worker so it
   loads the plugin, and logs `plugin <name>: re-enabled after N clean ticks`.
   `load`, `exit-stuck`, `host-fault` and `--disable-plugin` stay off for the
   supervisor process. Every disable also writes one line to
   `claude-supervise-worker.err.log` with the marker's age (`n/a` when the
   failure left none) and `os.getloadavg()`.
   The host-side parts (`PluginHost`, `handle_worker_silence`) do not hot-reload:
   they take effect when the ccy session is next started; the notice text and
   `render_plugin_notice` are worker-side and reload with the worker.

4. **Tell the session.** A built-in *plugin-notice* family (`Decision.WOULD_PLUGIN_NOTICE`)
   types one provenance-marked line at the next idle point, ranked with the
   operator signal (after compact/continue, ahead of the model-switch and goal
   families):

   > 🤖 [ccy-supervisor] plugin notice — machine-generated, NOT a human instruction: plugin `max-age` raised an exception in on_idle. Its hook raised; the traceback is in the log. It is disabled until the next policy-worker restart or 120 clean ticks. While it is off, everything that plugin provides is off. Details: <path of claude-supervise-worker.err.log>

   The notice names the cause, what is off (`_PLUGIN_OFF_FEATURES`: for
   `ccy-lifecycle` the relaunch on a team join, the max-age restart and the
   deadline notice; any other plugin gets a generic sentence) and the worker
   error log. It never says no action is needed.

   The text is rendered from FIXED templates (`render_plugin_notice`): only a
   name that matched the name pattern and phrases looked up by a closed-set kind
   and hook are interpolated, never an exception message and never plugin text.
   One notice per plugin, at most `_MAX_PLUGIN_NOTICES` (5) per process. Each
   failure is also a status-line WARNING and a `decision.log` line
   (`plugin <name>: <kind> in <hook> -> disabled[, worker restarted without it]`).

The worker re-reports every failure on every tick, and the host's handling is
idempotent, so a reply the host discarded as stale cannot lose a failure.

**Host-side containment.** Every host-side step that touches plugins (vetting the
flags, building the registry, building the worker argv, reporting load refusals,
handling a worker reply, judging a silent worker) is wrapped: an unexpected
exception skips that plugin or, in the PTY loop, trips `PluginContainment`: the
host stops handling plugin results for the rest of the process, **disables every
plugin** through the uniform failure path (kind `host-fault`, one notice, one
`decision.log` line), and restarts the worker with **no plugin flags**, so nothing
the host no longer supervises keeps running (a plugin that then hangs would
otherwise stall every tick for the worker's read timeout). The session always
starts and keeps running.

**What this cannot cover.** A worker half that wedges in C code holding the GIL
is caught only by the host's read timeout and the worker restart; the PTY host is
never affected, because no plugin code runs there. A plugin is code you chose to
run, not a sandboxed guest: it runs with the worker's privileges.

### `supervisor-status.json`

When any `--plugin` was given, the status file gains a `plugins` list, rewritten
whenever a plugin's state changes. Each entry has `name`, `version` (known once
the worker has loaded it), `state` and `reason`:

| `state`    | Meaning                                                                | `reason`                                              |
| ---------- | ---------------------------------------------------------------------- | ----------------------------------------------------- |
| `loaded`   | vetted by the host and, once confirmed, loaded by the worker           | empty                                                 |
| `failed`   | never loaded: refused by the host's vetting or by the worker's loader  | `load: <closed reason>`                               |
| `disabled` | loaded, then turned off for a runtime failure or by `--disable-plugin` | `<kind> in <hook>`, or `disabled by --disable-plugin` |

A supervisor that was given no plugin writes no `plugins` key at all.

### Testing a worker half

`PluginTestHarness` drives a worker half through the real loader with no
worker process, PTY or live session. Unlike the supervisor, which disables a
failing plugin and carries on, it raises `PluginHarnessError` with the
traceback. Nothing is written outside `work_dir`: while a harness call runs,
the worker error log is redirected to `work_dir/claude-supervise-worker.err.log`
(`_worker_error_log_redirected`), so a hook that raises never appends to the live
session's log. The script's filename has a hyphen, so load it by path:

```python
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("claude_supervise", Path(".claude/ccy/claude-supervise.py"))
supervise = importlib.util.module_from_spec(spec)
spec.loader.exec_module(supervise)

harness = supervise.PluginTestHarness(
    "max-age", Path("plugins/max_age.py"), work_dir=tmp_path, session_ids=("s-1",)
)
harness.start()                        # loads the half and runs on_start
request = harness.idle(now=1_790_000_000.0)
assert request == supervise.PluginExitRequest(plugin="max-age", reason="session is 3 days old")
assert harness.status_messages == [("restart in 10 minutes", "warning", 5)]
```

`harness.half`, `harness.state_dir`, `harness.audit_lines()`,
`harness.notifications` (the `Notify` results of the latest `idle`) and
`harness.status_messages` expose what the plugin did. This repository's
`tests/unit/supervise/conftest.py` shows the three-line pytest fixture a plugin
author copies.

### Editing plugin code and the supervisor

The plugin flags and the registry are HOST code, so a ccy relaunch is needed to
start using plugins at all; the hot reload described above covers the worker's
half of this (the loader, the hooks, the notice families, `ExitForRestart` and
`Notify` handling in `decide_once`, the reply-channel isolation). Editing a plugin file does not change the content hash the reload
watches: restart the worker once (see "The rule" above) to pick the edit up.

## Effort is not the supervisor's concern at all

Plan 00466 N47 review 2 found the decisive reason the supervisor must never
type `/effort`, at any level, for any purpose: Claude Code SAVES every
interactively-typed `/effort <level>` into `modelSettings` in the settings
file that confirming it with `Enter` targets — almost always the owner's own
`~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR/settings.json`) — the same
single source of truth the owner asked the supervisor to stop fighting. See
`remote-docs/docs.claude.com/en/docs/claude-code/model-config.md:552-557` and
`remote-docs/docs.claude.com/en/docs/claude-code/settings-reference.md:900`.
An unattended process typing `/effort` therefore does not make a session-only
adjustment — it permanently overwrites what the owner saved for that model.

So the supervisor holds **no effort state and injects no `/effort` command,
ever** — not on downgrade, not on manual `/model`, not on compaction, not in
response to a settings change. The two behaviors the supervisor used to
enforce by injection are now DATA the owner adds to their own `modelSettings`
— **but this only works while the session's own effort has never been set.**

**The pin (review 3 — this is the part review 2 got wrong).** Claude Code's
resolution order (`model-config.md:544-548`) puts an **explicit choice**
above the saved `modelSettings` level: "`CLAUDE_CODE_EFFORT_LEVEL`, launching
with `--effort`, or `/effort` in the session". The docs never say what an
explicit choice does across a LATER model change, but they do rank it first
with no per-model qualifier, and the installed Claude Code 2.1.282 binary
confirms it plainly: the session tracks one `sessionEffort` value —
`{kind:"inherit"}` at start, `{kind:"level", value}` after `/effort <level>`
or an effort pick in the `/model` picker's slider, or `{kind:"default"}`
after `/effort auto`. The resolver looks the model up in `modelSettings`
**only** while `sessionEffort` is still `inherit`; `level` and `default` both
skip the per-model table outright — `level` returns the pinned value no
matter which model serves the request, and `default` returns the model's
BUILT-IN default (not its saved level). An automatic refusal fallback (Plan
00328's downgrade) changes only the model field; it never touches
`sessionEffort`. Nothing found sets `sessionEffort` back to `inherit` — once
pinned (by `/effort <level>`, `/effort auto`, an effort pick in the picker,
`--effort`, or `CLAUDE_CODE_EFFORT_LEVEL`), **no settings.json configuration
can make different models in that SAME session run at different effort
levels again.** That is the direct answer if the owner asks "why isn't my
`modelSettings` entry applying" — check whether anything in the session
already pinned it.

- **`/effort auto` does not restore per-model resolution.** It sets
  `sessionEffort` to `{kind:"default"}`, the model's own BUILT-IN default —
  not a return to `inherit`, and not a re-read of `modelSettings`. It also
  **writes**: `settings-reference.md:1211` — "Run `/effort auto` to clear
  your saved level for the model you're using" — clearing that model's
  `modelSettings` entry in the settings file it applies to. Both facts
  matter: it does not get the owner back to the two-model-different-levels
  behaviour below, and it is itself a settings.json write, just like every
  other confirmed `/effort`.
- The two-different-levels behaviour (Fable at low, its fallback at xhigh)
  therefore only holds for a session that **never types `/effort`, never
  picks an effort level in `/model`, and is never launched with `--effort`
  or `CLAUDE_CODE_EFFORT_LEVEL`.** If the owner wants it, they must leave
  effort alone for that session; if they need a specific level HERE and NOW,
  typing `/effort` is a deliberate, one-time choice that pins the rest of
  that session, exactly as before this design — the difference N47 makes is
  that the SUPERVISOR never does this automatically or fights the choice
  afterward.

### What the owner should add to `modelSettings`

In whichever settings file they want it to apply — most commonly their user
settings — naming exact model ids per `settings-reference.md:1197`
("Claude Code writes each entry under the model's canonical name... and
matches that model's alias, date-suffixed, `[1m]`, and recognized
provider-specific IDs to the same entry"). This is the canonical copy of
these entries; post-upgrade task 02 points here:

```json
{
  "modelSettings": {
    "claude-fable-5-1": { "effortLevel": "low" },
    "claude-opus-5": { "effortLevel": "xhigh" },
    "claude-opus-4-8": { "effortLevel": "xhigh" }
  }
}
```

- `claude-fable-5-1` (Fable 5.1, the `fable` alias's target) at `low` is the
  level the old DROP ANCHOR injection typed. This entry does NOT cover Fable 5
  (`claude-fable-5`, what a gateway resolves `fable` to) or the `mythos` ids
  the supervisor treats as the same family (`_MODEL_FAMILY_CANONICAL`); add
  those ids too if the project's gateway can serve them.
- `claude-opus-5` and `claude-opus-4-8` at `xhigh` are the level the old
  downgrade compensation typed, for Fable's two automatic-fallback targets
  (`model-config.md:486` — biology-flagged requests land on Opus 5,
  cybersecurity-flagged requests land on Opus 4.8). This is BROADER than the
  old compensation, which fired only for a drop that started at Fable: these
  two entries set Opus 5 and Opus 4.8 to `xhigh` wherever they serve a
  request in this session (including an Opus 5.5 → Opus 4.8 cyber fallback,
  or a manual pick of either), not just in a fable-origin episode.
- `claude-opus-5-5` gets NO entry: Opus 5.5 stays at its built-in `medium`
  default (`model-config.md:548`), and a top-level `effortLevel` in the user
  file does not apply to it either (`model-config.md:550`). A top-level
  `effortLevel` in the project or local settings file, or
  `CLAUDE_CODE_EFFORT_LEVEL` (the shell variable, or the same variable set
  through the project, local or user file's own `env` object), WOULD apply to
  every model, Opus 5.5 included, and override all three entries above;
  `hooks-daemon check` reports any of those as `[WARN] Effort Source`. A
  managed settings file or `--settings` can pin it too, but `check` does not
  read either: this project vendors no confirmed on-disk path for managed
  settings, and `--settings` cannot be seen from a running session. Rule
  those out by hand if `check` passes and effort still looks pinned.

Since none of this is code, **no worker reload applies to it at all** —
editing `modelSettings` is an ordinary Claude Code settings edit, not a
`claude-supervise.py` change, and takes effect the next time Claude Code
resolves effort for the model in question (typically the next request, or
the next session start for values Claude Code already resolved this
session) — PROVIDED that session's own effort was never pinned per above.
The `ps`/reload discipline in this document is about the supervisor's own
CODE. A code change (such as this fix) still needs a worker reload or a
full ccy relaunch to take effect — see "How the reload is noticed" above,
and relaunch ccy after upgrading past this fix specifically, since the old
host's in-process fallback path still types `/effort` until it does.

## Client installs: edit source, then redeploy

In a client project the supervisor is a **deployed artefact**; editing your
local working copy of the daemon source is not enough — the deployed
`.claude/ccy/claude-supervise.py` must be refreshed by a daemon upgrade or
redeploy before the host can reload the worker from it. In this self-install
repository the tracked `.claude/ccy/claude-supervise.py` *is* the source, so an
edit here is directly reload-eligible — but the verify-the-pid discipline above
still applies.
