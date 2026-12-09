# Callout: scratch-sweep request records a reviewed clearing request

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
first clean stop. The `scratch-sweep apply --reviewed <request-id>` step that archives the approved entries is not
in this release yet.
