# Single-thread cutoff: a softer tier below the usage pause (#104)

The owner filed #104 for later pickup. It is folded into this plan because it reuses this plan's usage
snapshot and host resolution, and sits below the Phase 4 pause.

## The owner's decision (2026-12-04)

Answered in the lts-ops questions room, message `$8f-nqySKVRbTAGa2n2MutZvPtseVhDyRtkuZyITuVsA` (verified
human), verbatim on the two usage questions:

> runnign the account to the limit is something that we should be allowed to do or we're effecitvely
> reducing the size of the account, so B
>
> sub agnets and background jobs sohuld be wound down when approaching account limit yes, and we need ot
> trigger a compact when close to the limit as well to try to ensure we dont get left with a big conterxt
> and a cold cache.

What that settles for the questions below:

1. **Default on.** "Should be wound down" is a yes for every host, as #104 filed it: 95% of either
   window, configurable per host.
2. **Either window at 95%**, one threshold per window like `usage_compaction`.
3. **All three spawn kinds count**, including a background `Bash`: the owner named background jobs.
4. **The override clears the cutoff too.** Question 5 was answered B, running to the limit is allowed,
   so nothing holds past `usage-pause clear`; the cutoff has no override of its own.
5. **Status line marker: yes**, an engineering choice, so the reason a spawn is denied is visible.

Not built from the proposal below: step 2's one-time notice "when the threshold is first crossed".
Every deny already carries the wind-up instruction (harvest, commit and push, journal), and the
status line shows `🧵 no spawns` for as long as the cutoff holds. A separate notice would add only
a second copy of the same instruction (Task 7.1, built 2026-12-04).

The compact near the limit is Phase 9, already on by default at 97%.

## The proposal, as filed

At a usage threshold (95% by default, per host like `usage_ceiling`), once either window reaches it:

1. `PreToolUse` denies new parallel work: `Agent`/`Task`, and background spawns such as `Bash` with
   `run_in_background` and `Workflow`. Main-thread single-threaded work continues.
2. The main thread is told once, when the threshold is first crossed, and again in each deny reason, to
   wind up: let running sub-agents finish and harvest them, commit and push, journal.
3. Running sub-agents are not killed.

Ordering: below the pause, so a host can have a cutoff at 95% and a pause at 98%. It applies with no
`usage_ceiling` configured, because 95% is the default. While active it wins over the orchestrator-only
mode (Plan 00418, which runs in record-only simulated mode in this repository).

## How it relates to work already on file

- **Open question 5 of this plan** (a backstop the override cannot suppress) has option (b), a hard
  backstop at about 95% that pauses the session even under an override. A cutoff that holds under an
  override would be a softer variant (deny spawns, not pause). That is the coordinator's reading, not the
  owner's; either way both questions turn on what the override suppresses, so decide them together.
- **Plan 00471** (sub-agent token budget protection) bounds how much context each sub-agent spends, by
  forcing a handoff. The cutoff bounds how many start. Different levers on the same incident class (work
  lost to the 5-hour limit); they stay separate plans.
- **Plan 00501** (session modes) models `usage-paused` as a session mode. A cutoff is a second
  usage-driven state, so it belongs in that model if 00501 is built first.

## Questions for the owner

1. **Default on, or opt-in?** The issue makes 95% a default that applies on every host, including client
   projects that configured nothing. The pause, the only usage behaviour here that stops work, applies
   only on a host with a `usage_ceiling` entry. A default-on
   deny is a behaviour change for every installation at the next release.
2. **Which window and threshold:** either window at 95%, or a lower default for the seven-day window?
3. **Which spawns count:** `Agent`/`Task`, `Workflow`, `Bash` `run_in_background`. Is a background
   `Bash` that runs QA (the coordinator's own integration gate) also a "fan-out" to deny?
4. **Under an override:** does `usage-pause clear` also clear the cutoff, or does the cutoff hold (question
   5 option (b))? And does the cutoff have its own override for the rest of the window?
5. **Status line:** a marker while the cutoff is active?

Settled by existing rules, not questions: a stale or absent snapshot never fires the cutoff (this plan's Goals
rule, built by Tasks 4.6 and 4.7), and sub-agents already running are never killed.
