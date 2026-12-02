## 17:46 · decision · —

Owner ruling Q25 (verified human event $RKEjfTxHtEhp6HReahVIAuEd8wTxzEOEoPIhmUbuTOc, relayed by the coordinator): the coordinator should be able to call minor and patch releases; human gating of bug-fix releases is not wanted; the daemon's QA is the quality gate and the release is a lifecycle trigger. Major stays human-only.

Design revision 4 replaces revisions 1-3 (kept as DESIGN-v3.md): a RELEASE CALL line from the team's verified coordinator (role from the verified roster) in the questions room; the daemon verifies and creates the state file and a common-dir audit record; review protections F2-F6 kept. The ruling amends Plan 00631's "role only adds conduct" invariant and 00634's "role as approval" non-goal for this one act; Task 0.2 records that in those documents. Open: O-H hotfix, O-W accept-wip, O-C declared coordinator vs duty, O3 window. Phase 1 (verbs, state gate, ledger, version class, F5) needs no teamchat contract.
