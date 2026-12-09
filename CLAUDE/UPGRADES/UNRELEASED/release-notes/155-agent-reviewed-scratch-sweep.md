# Callout: agent-reviewed scratch clearing (scratch-sweep request and apply --reviewed)

**Plan**: 00474
**Audience**: operators

Addresses #608. `hooks-daemon scratch-sweep request <entry...> --reason "<why>"` is the first step of an agent
route for clearing scratch that is over its cap without a person at a terminal. It classifies the scratch root
fresh and refuses the whole request when any named entry is not a top-level DISPOSABLE or UNCERTAIN entry, so a
`.scratch-keep`, PROTECTED, REFERENCED, STUCK or in-use entry is never nominated. It records the request in the
main checkout's `untracked/scratch-review/` and prints a fixed reviewer prompt naming each entry's size, age, idle
time, whether a tracked file names it, and its git state. The request changes nothing in the scratch root. The
prompt is dispatched to the new read-only `hooks-daemon-scratch-sweep-reviewer` agent (Opus, deployed everywhere).
`branch_reject_dispatch_gate` admits it only byte for byte, once, fresh, on Opus or above, with the shipped
definition, and `branch_reject_verdict_recorder` records the reviewer's ARCHIVE or KEEP line for each entry from its
first clean stop.

`hooks-daemon scratch-sweep apply --reviewed <request-id>` then archives, restorably, only the entries that
verdict judged ARCHIVE. It refuses, archiving nothing, without a recorded verdict, after a withdrawal, a second time
for the same request, or when the reviewer approved nothing. Each approved entry must still be the very directory the
request read (device, inode and birth time), must have been idle for `scratch.caps.pressure_idle_minutes`, and is
judged again when claimed: a `.scratch-keep` added since, a process working inside it or a tracked file naming it
keeps it. No other entry, no session directory and no archive expiry is touched. The archive ids are printed and
recorded in `untracked/scratch-review/applied/`; each restores with `hooks-daemon scratch-sweep restore <archive-id>`.

Over the block cap, the R-SCRATCH-CAP deny, its handler guidance and the session-start cap advice now name this
route (request, the reviewer agent, then `apply --reviewed`) beside `scratch-sweep --apply`, which still needs a
human at a terminal.
