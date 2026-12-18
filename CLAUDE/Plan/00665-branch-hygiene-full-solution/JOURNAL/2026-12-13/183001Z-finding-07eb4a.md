## 18:30 · finding · — — Phase 1 audit complete

Phase 1 audit done. Two read-only surveys: one covering issues, plans and ledger 00474 (filed as subagent-reports/261213-inventory-sources.md), and one covering the code and the live estate. The code survey cites private coordination material, so it is folded into GAPS.md rather than filed here.

Main finding: M1 (deleting a merged remote branch with no backup) is already on main. The guard allows a delete proven by ancestry against the remote-tracking default plus a live ls-remote check, and the hygiene runner deletes merged remote copies under a lease with only a printed restore line. What is missing is tests that pin "no backup ref". M2 (park pushes and ignores pushRemote) and M3 (a verified human-approval delete) need building.

Owner direction, via the coordinator: the published guard-certain-roots branch is removed by our own tooling once v3.80.0 merges. This became acceptance A8.
