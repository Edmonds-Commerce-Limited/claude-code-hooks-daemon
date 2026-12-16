# Callout: branch-limit refusals now list every valid route

**Audience**: operators

For every project that sets a branch limit: each refusal from the branch-limit machinery (R-BRANCH-WIP-CAP, R-BRANCH-DORMANT, R-BRANCH-PARKED-POOL, R-BRANCH-MERGED-POOL, the new-work refusal over the cap, `hooks-daemon branch-preflight` and the SessionStart pool report) now ends with the same list of valid routes, in order: land the branch; merge finished, independently reviewed work into a declared release integration line (an open `release/*` branch listed in `branches.integration_lines`) and let CI run on the batch, after which the branch leaves the pool; file the no-value vote (`branch-reject request`); park it with a reason as a short bounded pause; or, on a genuine need, ask the owner to raise `branches.wip.cap`.

These are legitimate strategies, not workarounds. No refusal offers a destructive or forced route.
