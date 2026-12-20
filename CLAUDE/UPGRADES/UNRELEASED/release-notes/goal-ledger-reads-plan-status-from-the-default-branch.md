# Callout: the Stop hook's goal ledger retires a plan the default branch has finished

**Plan**: none (GitHub #1008)
**Audience**: operators

Reported as issue #1008. The goal ledger decided whether a ledgered plan was still In Progress from the PLAN.md in the working tree only, so a checkout that is behind the default branch (a shared main checkout the seat may not fast-forward) kept naming a plan as owed on every stop after the default branch had marked it Complete and moved it to `Completed/`. When the working tree reads a plan as In Progress, the ledger now also reads the plan directory at the default branch's remote-tracking ref (`origin/HEAD`, else `origin/main` or `origin/master`), and retires the plan if it is Complete or archived there, or no longer In Progress. It costs one `git ls-tree` plus one `git show` per still-live plan, and it fails open: no remote-tracking ref, a git error or a plan the ref does not list leaves the working-tree verdict as it was. The stop-hook challenge and the failsafe-cron suppressor both read the ledger through the same call, so both benefit.
