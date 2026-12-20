# Callout: the stop-hook branch ladder no longer claims a merged-pool refusal the guard does not make

**Plan**: none (GitHub #1003)
**Audience**: operators

With the merged pool past its cap and the open pool within its own, the stop hook printed "BRANCH POOL AT THE LIMIT (a new branch is refused)" and told the agent to sweep first. At the same moment `branch-preflight` said "A branch may be created: no pool refuses it", and the creation guard allowed the branch. The merged pool refuses creation only while the open pool is over its cap (Plan 00656 R3), and the ladder now asks the same condition the creation report does (one shared predicate). In that state its headline says "AT THE LIMIT (creation still goes ahead: this pool refuses only while the open pool is over its cap)". With the open pool over its cap, it still says the branch is refused. The parked pool and a pool in `mode: warn` are unchanged.
